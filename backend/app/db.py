from collections.abc import AsyncGenerator
import logging
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_connect_args = (
    {"statement_cache_size": 0}
    if "pooler.supabase.com" in settings.DATABASE_URL
    else {}
)

engine = create_async_engine(
    settings.DATABASE_URL,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
    connect_args=_connect_args,
    echo=False,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db() -> None:
    """Initialize pgvector extension, tables, and hybrid-search indexes."""
    # Import models so Base.metadata knows about them
    from app import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)

        # Safe idempotent migration for multi-user owner_id isolation
        await conn.execute(
            text("ALTER TABLE documents ADD COLUMN IF NOT EXISTS owner_id UUID")
        )
        await conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_documents_owner_id ON documents (owner_id)")
        )
        await conn.execute(
            text("ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_sha256_hash_key")
        )
        await conn.execute(
            text("DROP INDEX IF EXISTS ix_documents_sha256_hash")
        )
        await conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_documents_sha256_hash ON documents (sha256_hash)")
        )
        await conn.execute(
            text(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_owner_sha256
                ON documents (owner_id, sha256_hash)
                """
            )
        )

        # Full-text search GIN index for hybrid search (keyword + vector)
        await conn.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_chunks_content_fts
                ON document_chunks
                USING GIN (to_tsvector('english', content))
                """
            )
        )
        # HNSW index for fast approximate cosine similarity search
        await conn.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_chunks_embedding_hnsw
                ON document_chunks
                USING hnsw (embedding vector_cosine_ops)
                WITH (m = 16, ef_construction = 64)
                """
            )
        )
        # Enable RLS with no public policies so Supabase PostgREST/anon key cannot read/write tables directly
        await conn.execute(
            text("ALTER TABLE documents ENABLE ROW LEVEL SECURITY")
        )
        await conn.execute(
            text("ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY")
        )
    logger.info("Database initialized with pgvector and hybrid search indexes.")
