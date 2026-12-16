from contextlib import asynccontextmanager
import logging
import uuid
import httpx
from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.schemas import DailyQuotaOut
from app.db import init_db
from app.rate_limit import LeaseMiddleware, Limits, create_redis
from app.services.embeddings import ProviderConfigError, UpstreamProviderError
from app.routers import chat, documents, health

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.validate_deployment()
    await init_db()
    redis = create_redis(settings.REDIS_URL)
    _app.state.limits = Limits(settings, redis)
    logger.info("AI limits: %s", "Redis" if redis is not None else "per process")
    try:
        yield
    finally:
        if redis is not None:
            await redis.aclose()


app = FastAPI(
    title="Production RAG API",
    version="1.0.0",
    description="Production-ready Document Q&A with PostgreSQL + pgvector hybrid search.",
    lifespan=lifespan,
)
app.state.limits = Limits(settings)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    response = await call_next(request)
    response.headers["x-request-id"] = request_id
    return response


app.add_middleware(LeaseMiddleware)
# Register CORSMiddleware LAST so it is outermost and applies to error responses too
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["Retry-After", "X-Request-ID"],
)


@app.exception_handler(ProviderConfigError)
@app.exception_handler(UpstreamProviderError)
@app.exception_handler(httpx.RequestError)
async def provider_failure(request: Request, exc: Exception):
    logger.warning("Provider failure on %s: %s", request.url.path, type(exc).__name__)
    code = 503 if isinstance(exc, ProviderConfigError) else 502
    return JSONResponse(status_code=code, content={"detail": "AI service unavailable. Try again later."})


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled error on %s %s: %s", request.method, request.url.path, type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


@app.get("/api/quota", tags=["usage"])
async def daily_quota(
    request: Request, response: Response, user: AuthenticatedUser = Depends(get_current_user)
) -> DailyQuotaOut:
    response.headers["Cache-Control"] = "private, no-store"
    return await request.app.state.limits.daily_usage(user.id)


app.include_router(health.router)
app.include_router(documents.router)
app.include_router(chat.router)
