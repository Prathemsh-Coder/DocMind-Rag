from functools import lru_cache
from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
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
    TOP_K_CHUNKS: int = 6
    MIN_SIMILARITY_SCORE: float = 0.25
    MAX_QUESTION_CHARS: int = 2000

    # Security & Rate Limiting
    ALLOWED_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    UPLOAD_RATE_LIMIT_PER_MIN: int = 10
    CHAT_RATE_LIMIT_PER_MIN: int = 30
    ENVIRONMENT: Literal["development", "production"] = "development"

    @property
    def max_file_size_bytes(self) -> int:
        return self.MAX_FILE_SIZE_MB * 1024 * 1024

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
