from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.rate_limit import REDIS_ERRORS
from app.schemas import HealthOut

router = APIRouter(prefix="/api", tags=["health"])


@router.api_route("/health", methods=["GET", "HEAD"], response_model=HealthOut)
async def health_check(request: Request, db: AsyncSession = Depends(get_db)) -> HealthOut:
    settings = get_settings()
    redis = request.app.state.limits.redis
    redis_status = "disabled"
    if redis is not None:
        try:
            redis_status = "connected" if await redis.ping() else "error"
        except REDIS_ERRORS:
            redis_status = "error"
    db_ok = False
    pgvector_ok = False

    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
        ext = await db.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
        )
        pgvector_ok = ext.scalar_one_or_none() is not None
    except Exception:
        db_ok = False
        pgvector_ok = False

    return HealthOut(
        status="ok" if db_ok and pgvector_ok and redis_status != "error" else "degraded",
        redis=redis_status,
        database="connected" if db_ok else "error",
        pgvector=pgvector_ok,
        llm_provider=settings.LLM_PROVIDER,
        embedding_provider=settings.EMBEDDING_PROVIDER,
    )
