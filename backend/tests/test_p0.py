import logging
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, get_current_user
from app.config import Settings, get_settings
from app.db import get_db
from app.main import app
from app.routers import chat
from app.services import embeddings
from app.services.chunker import chunk_pages
from app.services.rag import _assemble_context


def test_hard_boundary_preserves_identifier_and_resets_on_new_page():
    pages = [(1, "A" * 795 + "ABCD-12345" + "B" * 795), (2, "Next page")]
    first, second, third = chunk_pages(pages)
    assert second.content[:150] == first.content[-150:]
    assert "ABCD-12345" in second.content
    assert second.char_count == 950
    assert third.content == "Next page" and third.page_number == 2
    assert "".join(c.content for c in chunk_pages(pages[:1], 800, 0)) == pages[0][1]


def test_context_budget_preserves_matches_and_deduplicates_shared_neighbor():
    def hit(i):
        return dict(document_id=1, chunk_index=i, content="ab")

    seeds = [hit(3), hit(1)]
    neighbors = {(1, 2): hit(2), (1, 4): hit(4)}
    assert _assemble_context(seeds, neighbors, 4) == seeds
    assert _assemble_context(seeds, neighbors, 6) == [hit(1), hit(2), hit(3)]


def test_render_requires_production_configuration_without_echoing_secrets():
    settings = Settings(_env_file=None, RENDER="true", SUPABASE_ANON_KEY="sensitive",
                        SUPABASE_URL="", ALLOWED_ORIGINS="*")
    with pytest.raises(RuntimeError, match="SUPABASE_URL") as exc:
        settings.validate_deployment()
    assert "sensitive" not in str(exc.value)
    settings.SUPABASE_URL = "https://example.supabase.co"
    settings.ALLOWED_ORIGINS = "https://example.vercel.app"
    settings.DATABASE_URL = "postgresql+asyncpg://localhost/test"
    settings.OPENAI_API_KEY = settings.GROQ_API_KEY = settings.GEMINI_API_KEY = "dummy"
    settings.validate_deployment()


@pytest.mark.asyncio
async def test_gemini_key_not_in_url_logs_or_error(monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "EMBEDDING_PROVIDER", "gemini")
    monkeypatch.setattr(get_settings(), "GEMINI_API_KEY", "dummy-secret")

    def respond(request):
        assert request.headers["x-goog-api-key"] == "dummy-secret"
        assert not request.url.query
        return httpx.Response(400, text="sensitive response")

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client)
    with caplog.at_level(logging.INFO), pytest.raises(embeddings.UpstreamProviderError) as exc:
        await embeddings.embed_texts(["sample"])
    assert "dummy-secret" not in caplog.text
    assert "sensitive response" not in str(exc.value)


@pytest.mark.parametrize("stream", [True, False])
def test_chat_releases_connection_and_sanitizes_provider_errors(monkeypatch, stream):
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one.return_value = True
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: AuthenticatedUser(uuid4()))

    async def retrieve(*args, **kwargs):
        assert db.rollback.await_count == 1
        return [dict(document_id=uuid4(), filename="x", content="data", page_number=1,
                     chunk_index=0, similarity=0.9)]

    async def generate(messages):
        assert db.rollback.await_count == 2
        raise embeddings.UpstreamProviderError("private detail")

    async def tokens(messages):
        yield await generate(messages)

    monkeypatch.setattr(chat, "retrieve_relevant_chunks", retrieve)
    monkeypatch.setattr(chat, "stream_answer", tokens)
    monkeypatch.setattr(chat, "generate_answer", generate)
    endpoint = "stream" if stream else "ask"
    response = TestClient(app).post("/api/chat/" + endpoint, json={"question": "test"})
    assert response.status_code == (200 if stream else 502)
    assert "private detail" not in response.text
    assert "AI service unavailable" in response.text
    assert db.rollback.await_count == 2
