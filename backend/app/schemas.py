from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, Field, field_validator


class DocumentOut(BaseModel):
    id: UUID
    filename: str
    content_type: str
    file_size_bytes: int
    sha256_hash: str
    status: Literal["processing", "ready", "failed"]
    error_message: str | None = None
    page_count: int | None = None
    chunk_count: int
    created_at: datetime
    deduplicated: bool = False

    model_config = {"from_attributes": True}


class DocumentListOut(BaseModel):
    documents: list[DocumentOut]
    total: int
    max_documents: int


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    document_ids: list[UUID] | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Optional list of document IDs to scope retrieval. None searches all ready documents.",
    )
    history: list[ChatMessage] = Field(
        default_factory=list,
        max_length=10,
        description="Recent conversation turns for follow-up context (capped at 10).",
    )

    @field_validator("question")
    @classmethod
    def strip_and_validate_question(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Question cannot be blank or whitespace only.")
        return cleaned


class CitationOut(BaseModel):
    document_id: UUID
    filename: str
    page_number: int | None = None
    chunk_index: int
    score: float
    snippet: str
    adjacent: bool = False


class ChatResponse(BaseModel):
    answer: str
    citations: list[CitationOut]
    grounded: bool


class UsageOut(BaseModel):
    used: int
    limit: int


class DailyQuotaOut(BaseModel):
    chats: UsageOut
    chunks: UsageOut
    resets_at: datetime


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    redis: Literal["connected", "disabled", "error"]
    database: Literal["connected", "error"]
    pgvector: bool
    llm_provider: str
    embedding_provider: str
