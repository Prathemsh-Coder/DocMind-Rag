from dataclasses import dataclass
import hashlib
import time
from uuid import UUID
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import httpx

from app.config import get_settings

_bearer = HTTPBearer(auto_error=False)

# Short-lived in-memory cache (token_sha256 -> (user, expires_at))
_AUTH_CACHE: dict[str, tuple["AuthenticatedUser", float]] = {}
_CACHE_TTL_SECONDS = 30.0


@dataclass(frozen=True)
class AuthenticatedUser:
    id: UUID
    email: str | None = None


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> AuthenticatedUser:
    """Validate Supabase access token via Supabase Auth /user endpoint."""
    settings = get_settings()
    if not settings.SUPABASE_URL or not settings.SUPABASE_ANON_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured on the server (missing SUPABASE_URL / SUPABASE_ANON_KEY).",
        )

    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = time.monotonic()

    cached = _AUTH_CACHE.get(cache_key)
    if cached and cached[1] > now:
        return cached[0]

    url = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/user"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                url,
                headers={
                    "apikey": settings.SUPABASE_ANON_KEY,
                    "Authorization": f"Bearer {token}",
                },
            )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to reach authentication service.",
        ) from exc

    if resp.status_code != 200:
        _AUTH_CACHE.pop(cache_key, None)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    data = resp.json()
    try:
        user_id = UUID(data["id"])
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user identity in token.",
        ) from exc

    user = AuthenticatedUser(id=user_id, email=data.get("email"))
    if len(_AUTH_CACHE) > 2000:
        _AUTH_CACHE.clear()
    _AUTH_CACHE[cache_key] = (user, now + _CACHE_TTL_SECONDS)
    return user
