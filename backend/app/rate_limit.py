"""Per-user and IP admission control for chat and document indexing."""
import hashlib
import logging
import time
from collections import deque
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

import anyio
from fastapi import HTTPException, Request
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import Settings
from app.schemas import DailyQuotaOut, UsageOut

logger = logging.getLogger(__name__)
Action = Literal["chat", "upload"]
LEASE_SECONDS = 3600
REDIS_ERRORS = (RedisError, OSError, TimeoutError)


def _prefix(action: Action, user: UUID) -> str:
    return f"docmind:{{{action}:{user}}}"

# All keys for a script share a Redis cluster hash slot. Use server time so
# different workers agree on window boundaries. Rejected calls consume no slots.
_WINDOW = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
for i, key in ipairs(KEYS) do
    redis.call('ZREMRANGEBYSCORE', key, '-inf', now - 60000)
    if redis.call('ZCARD', key) >= tonumber(ARGV[i]) then
        local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')[2]
        return math.max(1, math.ceil((oldest + 60000 - now) / 1000))
    end
end
for _, key in ipairs(KEYS) do
    redis.call('ZADD', key, now, ARGV[3])
    redis.call('EXPIRE', key, 60)
end
return 0
"""

# Reserve the AI work and its daily cost together. A crashed worker cannot
# leak a slot forever; a late release can only remove its own request ID.
_RESERVE = """
local now = tonumber(redis.call('TIME')[1])
local reset = 86400 - (now % 86400)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then return -1 end
local used = tonumber(redis.call('GET', KEYS[2]) or '0')
if used + tonumber(ARGV[3]) > tonumber(ARGV[2]) then return reset end
redis.call('INCRBY', KEYS[2], ARGV[3])
redis.call('EXPIREAT', KEYS[2], now + reset)
redis.call('ZADD', KEYS[1], now + tonumber(ARGV[5]), ARGV[4])
redis.call('EXPIRE', KEYS[1], ARGV[5])
return 0
"""


def create_redis(url: str) -> Redis | None:
    if not url:
        return None
    # Do not automatically replay a quota increment after an ambiguous timeout.
    return Redis.from_url(
        url, socket_connect_timeout=2, socket_timeout=2,
        retry=Retry(NoBackoff(), 0), max_connections=40, decode_responses=False,
    )


def _reject(message: str, seconds: int) -> None:
    raise HTTPException(429, f"{message} Retry in {seconds}s.",
                        headers={"Retry-After": str(seconds)})


def _unavailable() -> HTTPException:
    logger.warning("Shared request limits unavailable")
    return HTTPException(503, "Request limits temporarily unavailable. Retry in 5s.",
                         headers={"Retry-After": "5"})


class Limits:
    def __init__(self, settings: Settings, redis: Redis | None = None):
        self.settings = settings
        self.redis = redis
        self.windows: dict[str, deque[float]] = {}
        self.daily: dict[str, int] = {}
        self.day = 0
        self.active: dict[str, set[str]] = {}
        self.next_sweep = 0.0

    async def check(self, action: Action, user: UUID, ip: str) -> None:
        s = self.settings
        limits = ((s.CHAT_RATE_LIMIT_PER_MIN, s.CHAT_IP_LIMIT_PER_MIN)
                  if action == "chat" else (s.UPLOAD_RATE_LIMIT_PER_MIN, s.UPLOAD_IP_LIMIT_PER_MIN))
        prefix = f"docmind:{{{action}}}:minute:"
        keys = (prefix + str(user), prefix + "ip:" + hashlib.sha256(ip.encode()).hexdigest())
        if self.redis is not None:
            try:
                delay = await self.redis.eval(_WINDOW, 2, *keys, *limits, uuid4().hex)
            except REDIS_ERRORS:
                raise _unavailable() from None
            if delay:
                _reject("Rate limit exceeded.", delay)
            return

        now = time.monotonic()
        if now >= self.next_sweep:
            self.windows = {k: v for k, v in self.windows.items() if v and v[-1] > now - 60}
            self.next_sweep = now + 60
        for key, limit in zip(keys, limits):
            hits = self.windows.setdefault(key, deque())
            while hits and hits[0] <= now - 60:
                hits.popleft()
            if len(hits) >= limit:
                _reject("Rate limit exceeded.", int(60 - now + hits[0]) + 1)
        for key in keys:
            self.windows[key].append(now)

    async def daily_usage(self, user: UUID) -> DailyQuotaOut:
        chat = _prefix("chat", user)
        upload = _prefix("upload", user)
        if self.redis is not None:
            try:
                # Different hash slots: pipeline the reads without MULTI/EXEC.
                async with self.redis.pipeline(transaction=False) as pipe:
                    pipe.time().get(chat + ":daily").get(upload + ":daily")
                    clock, chats, chunks = await pipe.execute()
                day = clock[0] // 86400
            except REDIS_ERRORS:
                raise _unavailable() from None
        else:
            day = int(time.time()) // 86400
            usage = self.daily if day == self.day else {}
            chats, chunks = usage.get(chat), usage.get(upload)
        return DailyQuotaOut(
            chats=UsageOut(used=int(chats or 0), limit=self.settings.DAILY_CHAT_LIMIT),
            chunks=UsageOut(used=int(chunks or 0), limit=self.settings.DAILY_EMBEDDING_CHUNK_LIMIT),
            resets_at=datetime.fromtimestamp((day + 1) * 86400, timezone.utc),
        )

    async def reserve(self, action: Action, user: UUID, cost: int) -> tuple[str, str]:
        s = self.settings
        concurrency, quota = (
            (s.MAX_CONCURRENT_CHATS, s.DAILY_CHAT_LIMIT) if action == "chat"
            else (s.MAX_CONCURRENT_UPLOADS, s.DAILY_EMBEDDING_CHUNK_LIMIT)
        )
        prefix = _prefix(action, user)
        key, token = prefix + ":active", uuid4().hex
        if self.redis is not None:
            try:
                result = await self.redis.eval(
                    _RESERVE, 2, key, prefix + ":daily", concurrency, quota, cost, token, LEASE_SECONDS
                )
            except REDIS_ERRORS:
                raise _unavailable() from None
        else:
            day, elapsed = divmod(int(time.time()), 86400)
            if day != self.day:
                self.daily.clear()
                self.day = day
            used = self.daily.get(prefix, 0)
            if len(self.active.get(key, ())) >= concurrency:
                result = -1
            elif used + cost > quota:
                result = 86400 - elapsed
            else:
                self.active.setdefault(key, set()).add(token)
                self.daily[prefix] = used + cost
                result = 0
        if result == -1:
            _reject(f"Too many concurrent {action} requests.", 2)
        if result:
            _reject(f"Daily {action} quota exceeded.", result)
        return key, token

    async def release(self, key: str, token: str) -> None:
        if self.redis is not None:
            try:
                await self.redis.zrem(key, token)
            except REDIS_ERRORS:
                logger.warning("Could not release Redis slot; lease will expire")
        elif key in self.active:
            self.active[key].discard(token)
            if not self.active[key]:
                del self.active[key]


async def check_rate(request: Request, action: Action, user: UUID) -> None:
    # Only the ASGI server's trusted proxy configuration may interpret forwarded headers.
    ip = request.client.host if request.client else "unknown"
    await request.app.state.limits.check(action, user, ip)


async def reserve_ai(request: Request, action: Action, user: UUID, cost: int = 1) -> None:
    limits = request.app.state.limits
    request.state.ai_lease = (limits, await limits.reserve(action, user, cost))


class LeaseMiddleware:
    """Run cleanup after the last SSE frame, including disconnects and failures."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await self.app(scope, receive, send)
        finally:
            lease = scope.get("state", {}).pop("ai_lease", None)
            if lease:
                limits, slot = lease
                with anyio.move_on_after(5, shield=True):
                    await limits.release(*slot)
