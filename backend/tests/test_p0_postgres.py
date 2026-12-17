"""Integration checks. Only run against a disposable local rag_p0_test database."""
import asyncio
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, event

from app.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.db import AsyncSessionLocal, engine, init_db
from app.main import app
from app.models import Document
from app.routers import chat, documents
from app.services import rag
from app.services.embeddings import UpstreamProviderError
from app.services.extractor import ExtractedDocument


@pytest.mark.skipif(
    engine.url.host not in {"localhost", "127.0.0.1"} or engine.url.database != "rag_p0_test",
    reason="Requires local disposable rag_p0_test with pgvector",
)
@pytest.mark.asyncio
async def test_concurrent_uploads_and_scoped_retrieval(monkeypatch):
    await init_db()
    owner, other = uuid4(), uuid4()
    settings = get_settings()
    monkeypatch.setattr(settings, "MAX_DOCUMENTS", 1)
    monkeypatch.setattr(settings, "TOP_K_CHUNKS", 1)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: AuthenticatedUser(owner))
    started, release = asyncio.Event(), asyncio.Event()
    vector = [1.0] + [0.0] * (settings.EMBEDDING_DIMENSIONS - 1)
    calls = []

    async def embed(texts):
        calls.append(texts)
        started.set()
        await asyncio.wait_for(release.wait(), 10)
        return [vector if text == "needle" else [-x for x in vector] for text in texts]

    def extract(**kwargs):
        pages = [(1, "previous"), (2, "needle"), (3, "next"), (4, "unrelated")]
        return ExtractedDocument("test.pdf", "application/pdf", pages, 4, 27)

    monkeypatch.setattr(documents, "extract_document", extract)
    monkeypatch.setattr(documents, "embed_texts", embed)
    monkeypatch.setattr(rag, "embed_texts", embed)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async def upload(content):
                return await client.post("/api/documents/upload", files={"file": ("test.pdf", b"%PDF-" + content)})

            first = asyncio.create_task(upload(b"first"))
            try:
                await asyncio.wait_for(started.wait(), 5)
                assert engine.pool.checkedout() == 0
                duplicate, over_quota = await asyncio.gather(upload(b"first"), upload(b"second"))
                assert duplicate.status_code == over_quota.status_code == 409
                assert "already" in duplicate.json()["detail"]
                assert "limit" in over_quota.json()["detail"]
                assert len(calls) == 1
            finally:
                release.set()
                response = await first
            assert response.status_code == 201
            document_id = response.json()["id"]
            assert (await upload(b"first")).json()["deduplicated"]

            async def generate(messages):
                assert engine.pool.checkedout() == 0
                assert "unrelated" not in messages[-1]["content"]
                assert all(word in messages[-1]["content"] for word in ("previous", "needle", "next"))
                return "previous [S1] needle [S2] next [S3]"

            monkeypatch.setattr(chat, "generate_answer", generate)
            queries = []

            def record(conn, cursor, statement, *args):
                queries.append(statement)

            event.listen(engine.sync_engine, "before_cursor_execute", record)
            try:
                answer = await client.post("/api/chat/ask", json={"question": "needle"})
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", record)
            assert [c["page_number"] for c in answer.json()["citations"]] == [1, 2, 3]
            assert [c["adjacent"] for c in answer.json()["citations"]] == [True, False, True]
            assert len(queries) == 4  # EXISTS, vector, FTS, all neighbors

            monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: AuthenticatedUser(other))
            assert (await client.get("/api/documents")).json()["total"] == 0
            assert (await client.delete("/api/documents/" + document_id)).status_code == 404
            for endpoint in ("ask", "stream"):
                result = await client.post("/api/chat/" + endpoint, json={
                    "question": "needle", "document_ids": [document_id],
                })
                assert "No indexed documents" in result.text
                assert document_id not in result.text
            async with AsyncSessionLocal() as db:
                assert not await rag.retrieve_relevant_chunks(db, "needle", other)

            async def fail(texts):
                raise UpstreamProviderError("private provider error")

            monkeypatch.setattr(documents, "embed_texts", fail)
            failure = await upload(b"first")
            assert failure.status_code == 502 and "private" not in failure.text
            assert (await client.get("/api/documents")).json()["total"] == 0
            monkeypatch.setattr(documents, "embed_texts", embed)
            # Two independent requests contend for the last slot from an empty workspace.
            results = await asyncio.gather(upload(b"first"), upload(b"second"))
            assert sorted(result.status_code for result in results) == [201, 409]
            assert (await client.get("/api/documents")).json()["total"] == 1

            # Even with matching content in both workspaces, return only this owner's pages.
            other_answer = await client.post("/api/chat/ask", json={"question": "needle"})
            assert len(other_answer.json()["citations"]) == 3
            assert document_id not in other_answer.text

            # Deliberately invert the vector ranking. FTS must still contribute the
            # correct page, and filtered neighbors must not re-enter the context.
            async def inverted(*args):
                return [-x for x in vector]

            async def score(instruction, payload):
                assert engine.pool.checkedout() == 0
                assert len(payload["passages"]) == 4
                return {"scores": {k: 95 if p["part"] == 1 else 5 for k, p in payload["passages"].items()}}

            monkeypatch.setattr(rag, "query_embedding", inverted)
            monkeypatch.setattr(rag, "model_json", score)
            monkeypatch.setattr(settings, "RERANK_ENABLED", True)
            async with AsyncSessionLocal() as db:
                hits = await rag.retrieve_relevant_chunks(db, "needle", other)
            assert [(h["page_number"], h["rerank_score"]) for h in hits] == [(2, 95)]
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(Document).where(Document.owner_id.in_([owner, other])))
            await db.commit()
        await engine.dispose()
