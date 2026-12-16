import asyncio
import os
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from redis.exceptions import ConnectionError

from app.auth import AuthenticatedUser, get_current_user
from app.config import Settings, get_settings
from app.db import get_db
from app.main import app
from app.rate_limit import Limits, create_redis
from app.routers import chat
from app.services import rag

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def workers():
    url = os.getenv("TEST_REDIS_URL", "")
    if not url or urlsplit(url).hostname not in {"127.0.0.1", "localhost"}:
        pytest.skip("Set TEST_REDIS_URL to a disposable local Redis")
    a, b = create_redis(url), create_redis(url)
    try:
        yield a, b
    finally:
        await a.aclose()
        await b.aclose()


async def test_local_user_and_ip_windows_expire(monkeypatch):
    clock = MagicMock()
    clock.monotonic.return_value = 100
    monkeypatch.setattr("app.rate_limit.time", clock)
    limits = Limits(Settings(CHAT_RATE_LIMIT_PER_MIN=1, CHAT_IP_LIMIT_PER_MIN=1))
    user = uuid4()
    await limits.check("chat", user, "1.2.3.4")
    for who, ip in [(user, "5.6.7.8"), (uuid4(), "1.2.3.4")]:
        with pytest.raises(HTTPException) as exc:
            await limits.check("chat", who, ip)
        assert exc.value.status_code == 429 and "Retry-After" in exc.value.headers
    await limits.check("chat", uuid4(), "5.6.7.8")
    clock.monotonic.return_value += 60
    await limits.check("chat", user, "1.2.3.4")


async def test_local_daily_reset_and_release(monkeypatch):
    clock = MagicMock()
    clock.time.return_value = 86399
    monkeypatch.setattr("app.rate_limit.time", clock)
    limits = Limits(Settings(DAILY_EMBEDDING_CHUNK_LIMIT=5, MAX_CONCURRENT_UPLOADS=1))
    user = uuid4()
    lease = await limits.reserve("upload", user, 4)
    assert (await limits.daily_usage(user)).chunks.used == 4
    with pytest.raises(HTTPException, match="concurrent"):
        await limits.reserve("upload", user, 1)
    await limits.release(*lease)
    with pytest.raises(HTTPException, match="Daily") as exc:
        await limits.reserve("upload", user, 2)
    assert exc.value.headers["Retry-After"] == "1"
    clock.time.return_value += 1
    assert (await limits.daily_usage(user)).chunks.used == 0
    await limits.reserve("upload", user, 5)


async def test_quota_endpoint_is_private_read_only_and_shared(workers, monkeypatch):
    settings = Settings(DAILY_CHAT_LIMIT=9, DAILY_EMBEDDING_CHUNK_LIMIT=101)
    writer, reader = [Limits(settings, redis) for redis in workers]
    monkeypatch.setattr(app.state, "limits", reader)
    user = AuthenticatedUser(uuid4())
    for action, cost in [("chat", 1), ("upload", 23)]:
        slot = await writer.reserve(action, user.id, cost)
        await writer.release(*slot)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/quota")).status_code in (401, 503)
        monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
        for _ in range(2):
            response = await client.get("/api/quota")
            assert "no-store" in response.headers["cache-control"]
            data = response.json()
            assert data["chats"] == {"used": 1, "limit": 9}
            assert data["chunks"] == {"used": 23, "limit": 101}
            assert data["resets_at"].endswith("T00:00:00Z")
        monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: AuthenticatedUser(uuid4()))
        other = (await client.get(f"/api/quota?user={user.id}")).json()
        assert other["chats"]["used"] == other["chunks"]["used"] == 0


async def test_distributed_user_and_ip_limits_are_atomic(workers):
    settings = Settings(CHAT_RATE_LIMIT_PER_MIN=3, CHAT_IP_LIMIT_PER_MIN=3)
    a, b = [Limits(settings, r) for r in workers]
    user, ip = uuid4(), uuid4().hex
    results = await asyncio.gather(*[
        w.check("chat", user, ip) for w in [a, b] * 8
    ], return_exceptions=True)
    assert results.count(None) == 3
    assert sum(isinstance(r, HTTPException) and r.status_code == 429 for r in results) == 13
    with pytest.raises(HTTPException):
        await a.check("chat", user, uuid4().hex)
    with pytest.raises(HTTPException):
        await b.check("chat", uuid4(), ip)
    await b.check("upload", user, ip)


async def test_shared_concurrency_and_chunk_budget(workers):
    settings = Settings(MAX_CONCURRENT_UPLOADS=1, DAILY_EMBEDDING_CHUNK_LIMIT=10)
    a, b = [Limits(settings, r) for r in workers]
    user = uuid4()
    lease = await a.reserve("upload", user, 6)
    assert 0 < await workers[1].ttl(lease[0]) <= 3600
    with pytest.raises(HTTPException, match="concurrent"):
        await b.reserve("upload", user, 1)
    await a.release(*lease)
    next_lease = await b.reserve("upload", user, 4)
    await a.release(*lease)  # stale cleanup cannot release a different request
    assert await workers[0].zcard(lease[0]) == 1
    await b.release(*next_lease)
    with pytest.raises(HTTPException, match="Daily") as exc:
        await a.reserve("upload", user, 1)
    assert 0 < int(exc.value.headers["Retry-After"]) <= 86400


async def test_query_cache_scoped_by_user_model_and_ttl(workers, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    monkeypatch.setattr(settings, "QUERY_CACHE_TTL_SECONDS", 1)
    embed = AsyncMock(return_value=[[0.5, 1.0]])
    monkeypatch.setattr(rag, "embed_texts", embed)
    user, question = uuid4(), "Private content " + uuid4().hex
    for worker in workers:
        assert await rag.query_embedding(question, user, worker) == [0.5, 1.0]
    assert embed.await_count == 1
    await rag.query_embedding(question, uuid4(), workers[0])
    monkeypatch.setattr(settings, "GEMINI_EMBEDDING_MODEL", "different-model")
    await rag.query_embedding(question, user, workers[0])
    assert embed.await_count == 3
    await asyncio.sleep(1.1)
    await rag.query_embedding(question, user, workers[1])
    assert embed.await_count == 4


async def test_redis_outage_blocks_new_work_but_cache_is_optional(monkeypatch):
    redis = AsyncMock()
    redis.eval.side_effect = redis.get.side_effect = ConnectionError("private URL")
    limits = Limits(Settings(), redis)
    with pytest.raises(HTTPException) as exc:
        await limits.check("chat", uuid4(), "local")
    assert exc.value.status_code == 503 and "private" not in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        await limits.reserve("chat", uuid4(), 1)
    assert exc.value.status_code == 503
    monkeypatch.setattr(rag, "embed_texts", AsyncMock(return_value=[[1.0]]))
    assert await rag.query_embedding("text", uuid4(), redis) == [1.0]


async def test_health_distinguishes_redis_modes(monkeypatch):
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = 1
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    limits = Limits(Settings())
    monkeypatch.setattr(app.state, "limits", limits)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/health")).json()["redis"] == "disabled"
        limits.redis = AsyncMock()
        limits.redis.ping.return_value = True
        assert (await client.get("/api/health")).json()["redis"] == "connected"
        limits.redis.ping.side_effect = ConnectionError("private URL")
        result = (await client.get("/api/health")).json()
        assert result["redis"] == "error" and result["status"] == "degraded"


async def test_bad_cache_entry_is_replaced_and_write_failure_does_not_break_chat(monkeypatch):
    monkeypatch.setattr(get_settings(), "EMBEDDING_DIMENSIONS", 2)
    monkeypatch.setattr(get_settings(), "QUERY_CACHE_TTL_SECONDS", 60)
    redis = AsyncMock()
    redis.get.return_value = b"bad"
    redis.set.side_effect = ConnectionError("private URL")
    monkeypatch.setattr(rag, "embed_texts", AsyncMock(return_value=[[1.0, 0.5]]))
    assert await rag.query_embedding("private question", uuid4(), redis) == [1.0, 0.5]
    assert "private question" not in redis.get.await_args.args[0]
    redis.set.assert_awaited_once()


@pytest.mark.parametrize("disconnect", [False, True])
async def test_stream_retains_lease_until_last_token(workers, monkeypatch, disconnect):
    settings = Settings(MAX_CONCURRENT_CHATS=1, DAILY_CHAT_LIMIT=2)
    user = AuthenticatedUser(uuid4())
    monkeypatch.setattr(app.state, "limits", Limits(settings, workers[0]))
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one.return_value = True
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    chunk = dict(document_id=uuid4(), filename="notes", content="data",
                 page_number=1, chunk_index=0, similarity=1)
    monkeypatch.setattr(chat, "retrieve_relevant_chunks", AsyncMock(return_value=[chunk]))
    monkeypatch.setattr(chat, "generate_answer", AsyncMock(return_value="ok"))
    started, finish = asyncio.Event(), asyncio.Event()

    async def tokens(messages):
        started.set()
        await finish.wait()
        yield "ok"

    monkeypatch.setattr(chat, "stream_answer", tokens)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        body = {"question": "test"}
        stream = asyncio.create_task(client.post("/api/chat/stream", json=body))
        try:
            await asyncio.wait_for(started.wait(), 5)
            response = await client.post("/api/chat/ask", json=body)
            assert response.status_code == 429 and "concurrent" in response.text
        finally:
            if disconnect:
                stream.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await stream
            else:
                finish.set()
                assert "event: done" in (await stream).text
        assert (await client.post("/api/chat/ask", json=body)).status_code == 200
        response = await client.post("/api/chat/stream", json=body)
        assert response.status_code == 429 and "Daily" in response.text
