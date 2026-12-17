import json
import logging
from collections.abc import AsyncIterator
from uuid import UUID
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.db import get_db
from app.models import Document
from app.rate_limit import check_rate, reserve_ai
from app.schemas import ChatRequest, ChatResponse
from app.services.citations import CitedAnswer
from app.services.llm import build_messages, claims_supported, generate_answer, stream_answer
from app.services.rag import retrieve_relevant_chunks
from app.services.rewrite import retrieval_question

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["chat"])

NO_DOCS_MSG = "No indexed documents are available yet. Please upload a document first."
NO_MATCH_MSG = "I couldn't find relevant information in your uploaded documents to answer that question."


async def _has_ready_documents(
    db: AsyncSession, owner_id: UUID, document_ids: list | None
) -> bool:
    stmt = (
        select(Document.id)
        .where(Document.owner_id == owner_id)
        .where(Document.status == "ready")
    )
    if document_ids:
        stmt = stmt.where(Document.id.in_(document_ids))
    exists = (await db.execute(select(stmt.exists()))).scalar_one()
    await db.rollback()  # Release the connection before embedding the question.
    return bool(exists)


async def _retrieve(request: Request, body: ChatRequest, user: AuthenticatedUser, db: AsyncSession) -> list[dict]:
    await reserve_ai(request, "chat", user.id)
    query = await retrieval_question(body.question, body.history)
    chunks = await retrieve_relevant_chunks(
        db, query, owner_id=user.id, document_ids=body.document_ids,
        redis=request.app.state.limits.redis,
    )
    await db.rollback()  # No transaction during generation or streaming.
    return chunks


async def _complete_answer(body: ChatRequest, chunks: list[dict]) -> ChatResponse:
    messages = build_messages(body.question, chunks, body.history)
    draft = await generate_answer(messages)
    cited = CitedAnswer(chunks, body.question)
    text = cited.feed(draft, final=True)
    if get_settings().VERIFY_CLAIMS and not await claims_supported(body.question, text, cited.citations):
        return ChatResponse(
            answer="I couldn't verify the answer against the uploaded documents.",
            citations=[], grounded=False,
        )
    return ChatResponse(answer=text, citations=cited.citations, grounded=bool(cited.citations))


@router.post("/ask", response_model=ChatResponse)
async def ask_question(
    request: Request,
    body: ChatRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ChatResponse:
    await check_rate(request, "chat", user.id)

    if not await _has_ready_documents(db, user.id, body.document_ids):
        return ChatResponse(answer=NO_DOCS_MSG, citations=[], grounded=False)

    chunks = await _retrieve(request, body, user, db)
    if not chunks:
        return ChatResponse(answer=NO_MATCH_MSG, citations=[], grounded=False)

    return await _complete_answer(body, chunks)


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.post("/stream")
async def ask_question_stream(
    request: Request,
    body: ChatRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    await check_rate(request, "chat", user.id)

    if not await _has_ready_documents(db, user.id, body.document_ids):
        async def _empty_stream() -> AsyncIterator[str]:
            yield _sse_event("citations", {"citations": []})
            yield _sse_event("token", {"token": NO_DOCS_MSG})
            yield _sse_event("done", {"grounded": False})

        return StreamingResponse(_empty_stream(), media_type="text/event-stream")

    chunks = await _retrieve(request, body, user, db)
    if not chunks:
        async def _no_match_stream() -> AsyncIterator[str]:
            yield _sse_event("citations", {"citations": []})
            yield _sse_event("token", {"token": NO_MATCH_MSG})
            yield _sse_event("done", {"grounded": False})

        return StreamingResponse(_no_match_stream(), media_type="text/event-stream")

    async def _event_generator() -> AsyncIterator[str]:
        cited = CitedAnswer(chunks, body.question)
        try:
            # Never emit a provisional answer when strict verification is enabled.
            if get_settings().VERIFY_CLAIMS:
                result = await _complete_answer(body, chunks)
                yield _sse_event("token", {"token": result.answer})
                yield _sse_event("citations", {"citations": result.model_dump(mode="json")["citations"]})
                yield _sse_event("done", {"grounded": result.grounded})
                return
            messages = build_messages(body.question, chunks, body.history)
            async for token in stream_answer(messages):
                if await request.is_disconnected():
                    logger.info("Client disconnected mid-stream.")
                    return
                if ready := cited.feed(token):
                    yield _sse_event("token", {"token": ready})
            if tail := cited.feed("", final=True):
                yield _sse_event("token", {"token": tail})
            yield _sse_event("citations", {"citations": [c.model_dump(mode="json") for c in cited.citations]})
            yield _sse_event("done", {"grounded": bool(cited.citations)})
        except Exception as exc:
            logger.warning("Stream failed: %s", type(exc).__name__)
            yield _sse_event("error", {"detail": "AI service unavailable. Try again later."})

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
