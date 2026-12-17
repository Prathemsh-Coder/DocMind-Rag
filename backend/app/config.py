from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _https_origin(value: str) -> bool:
    try:
        url = urlsplit(value)
        # Accessing port rejects non-numeric and out-of-range values.
        return bool(
            url.scheme == "https" and url.hostname and url.port != 0
            and url.username is None and not (url.path or url.query or url.fragment)
            and "*" not in value and not any(c.isspace() for c in value)
        )
    except ValueError:
        return False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        hide_input_in_errors=True,
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://rag:rag_password@localhost:5432/rag_db"

    # Supabase Auth (required for multi-user isolation)
    SUPABASE_URL: str = ""
    SUPABASE_ANON_KEY: str = ""

    # Providers
    LLM_PROVIDER: Literal["openai", "groq", "ollama"] = "openai"
    EMBEDDING_PROVIDER: Literal["openai", "gemini", "ollama"] = "openai"

    # OpenAI
    OPENAI_API_KEY: str = ""
    OPENAI_CHAT_MODEL: str = "gpt-4o-mini"
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    EMBEDDING_DIMENSIONS: int = 1536

    # Groq (OpenAI-compatible fast LLM inference)
    GROQ_API_KEY: str = ""
    GROQ_CHAT_MODEL: str = "llama-3.3-70b-versatile"

    # Gemini (free-tier cloud embeddings)
    GEMINI_API_KEY: str = ""
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"

    # Ollama
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_CHAT_MODEL: str = "llama3.2"
    OLLAMA_EMBEDDING_MODEL: str = "nomic-embed-text"

    # Upload & Chunking Guardrails
    MAX_FILE_SIZE_MB: int = 10
    MAX_DOCUMENTS: int = 50
    MAX_EXTRACTED_CHARS: int = 500_000
    CHUNK_SIZE: int = 800
    CHUNK_OVERLAP: int = 150

    # Retrieval
    TOP_K_CHUNKS: int = Field(6, ge=1, le=50)
    MAX_CONTEXT_CHARS: int = Field(12000, gt=0)
    MIN_SIMILARITY_SCORE: float = 0.25
    RERANK_ENABLED: bool = True
    MIN_RERANK_SCORE: int = Field(50, ge=0, le=100)
    VERIFY_CLAIMS: bool = False
    MAX_QUESTION_CHARS: int = 2000

    # Security & Rate Limiting
    ALLOWED_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    REDIS_URL: str = Field("", repr=False)
    QUERY_CACHE_TTL_SECONDS: int = Field(3600, ge=0)
    UPLOAD_RATE_LIMIT_PER_MIN: int = Field(10, gt=0)
    CHAT_RATE_LIMIT_PER_MIN: int = Field(30, gt=0)
    UPLOAD_IP_LIMIT_PER_MIN: int = Field(50, gt=0)
    CHAT_IP_LIMIT_PER_MIN: int = Field(150, gt=0)
    DAILY_CHAT_LIMIT: int = Field(200, gt=0)
    DAILY_EMBEDDING_CHUNK_LIMIT: int = Field(5000, gt=0)
    MAX_CONCURRENT_CHATS: int = Field(2, gt=0)
    MAX_CONCURRENT_UPLOADS: int = Field(1, gt=0)
    ENVIRONMENT: Literal["development", "production"] = "development"

    RENDER: str = ""

    def validate_deployment(self) -> None:
        if self.REDIS_URL and not self.REDIS_URL.startswith(("redis://", "rediss://")):
            raise RuntimeError("REDIS_URL must use redis:// or rediss://")
        if not 0 <= self.CHUNK_OVERLAP < self.CHUNK_SIZE:
            raise RuntimeError("Require 0 <= CHUNK_OVERLAP < CHUNK_SIZE")
        if self.MAX_CONTEXT_CHARS < self.CHUNK_SIZE + self.CHUNK_OVERLAP:
            raise RuntimeError("MAX_CONTEXT_CHARS must fit at least one chunk")
        if self.ENVIRONMENT != "production" and self.RENDER.lower() != "true":
            return
        required = {"SUPABASE_ANON_KEY": self.SUPABASE_ANON_KEY}
        for provider in {self.LLM_PROVIDER, self.EMBEDDING_PROVIDER} - {"ollama"}:
            name = provider.upper() + "_API_KEY"
            required[name] = getattr(self, name)
        invalid = [
            key for key, value in required.items()
            if not value.strip() or value.startswith(("your-", "gsk_your-", "sk-your-", "AIza-your-"))
        ]
        if not _https_origin(self.SUPABASE_URL.rstrip("/")) or "your-project-ref" in self.SUPABASE_URL:
            invalid.append("SUPABASE_URL")
        if not self.DATABASE_URL or self.DATABASE_URL == Settings.model_fields["DATABASE_URL"].default:
            invalid.append("DATABASE_URL")
        if not self.cors_origins or not all(map(_https_origin, self.cors_origins)):
            invalid.append("ALLOWED_ORIGINS")
        if invalid:
            raise RuntimeError("Invalid production settings: " + ", ".join(invalid))

    @property
    def max_file_size_bytes(self) -> int:
        return self.MAX_FILE_SIZE_MB * 1024 * 1024

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
