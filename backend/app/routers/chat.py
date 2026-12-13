import json
import logging
from collections.abc import AsyncIterator
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.db import get_db
from app.models import Document
from app.rate_limit import SlidingWindowRateLimiter, get_client_ip
from app.schemas import ChatRequest, ChatResponse
from app.services.embeddings import ProviderConfigError, UpstreamProviderError
from app.services.llm import build_messages, generate_answer, stream_answer
from app.services.rag import retrieve_relevant_chunks, to_citations

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["chat"])

_settings = get_settings()
_chat_limiter = SlidingWindowRateLimiter(
    max_requests=_settings.CHAT_RATE_LIMIT_PER_MIN, window_seconds=60
)

NO_DOCS_MSG = "No indexed documents are available yet. Please upload a document first."
NO_MATCH_MSG = "I couldn't find relevant information in your uploaded documents to answer that question."


async def _has_ready_documents(
    db: AsyncSession, owner_id: UUID, document_ids: list | None
) -> bool:
    stmt = (
        select(func.count(Document.id))
        .where(Document.owner_id == owner_id)
        .where(Document.status == "ready")
    )
    if document_ids:
        stmt = stmt.where(Document.id.in_(document_ids))
    count = (await db.execute(stmt)).scalar_one()
    return count > 0


@router.post("/ask", response_model=ChatResponse)
async def ask_question(
    request: Request,
    body: ChatRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ChatResponse:
    _chat_limiter.check(f"{user.id}:{get_client_ip(request)}")

    if not await _has_ready_documents(db, user.id, body.document_ids):
        return ChatResponse(answer=NO_DOCS_MSG, citations=[], grounded=False)

    try:
        chunks = await retrieve_relevant_chunks(
            db, body.question, owner_id=user.id, document_ids=body.document_ids
        )
        if not chunks:
            return ChatResponse(answer=NO_MATCH_MSG, citations=[], grounded=False)

        messages = build_messages(body.question, chunks, body.history)
        answer = await generate_answer(messages)
        return ChatResponse(
            answer=answer,
            citations=to_citations(chunks),
            grounded=True,
        )
    except ProviderConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except UpstreamProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.post("/stream")
async def ask_question_stream(
    request: Request,
    body: ChatRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    _chat_limiter.check(f"{user.id}:{get_client_ip(request)}")

    if not await _has_ready_documents(db, user.id, body.document_ids):
        async def _empty_stream() -> AsyncIterator[str]:
            yield _sse_event("citations", {"citations": []})
            yield _sse_event("token", {"token": NO_DOCS_MSG})
            yield _sse_event("done", {"grounded": False})

        return StreamingResponse(_empty_stream(), media_type="text/event-stream")

    try:
        chunks = await retrieve_relevant_chunks(
            db, body.question, owner_id=user.id, document_ids=body.document_ids
        )
    except ProviderConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except UpstreamProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc

    if not chunks:
        async def _no_match_stream() -> AsyncIterator[str]:
            yield _sse_event("citations", {"citations": []})
            yield _sse_event("token", {"token": NO_MATCH_MSG})
            yield _sse_event("done", {"grounded": False})

        return StreamingResponse(_no_match_stream(), media_type="text/event-stream")

    citations_payload = [c.model_dump(mode="json") for c in to_citations(chunks)]
    messages = build_messages(body.question, chunks, body.history)

    async def _event_generator() -> AsyncIterator[str]:
        yield _sse_event("citations", {"citations": citations_payload})
        try:
            async for token in stream_answer(messages):
                if await request.is_disconnected():
                    logger.info("Client disconnected mid-stream.")
                    return
                yield _sse_event("token", {"token": token})
            yield _sse_event("done", {"grounded": True})
        except (ProviderConfigError, UpstreamProviderError) as exc:
            yield _sse_event("error", {"detail": str(exc)})
        except Exception as exc:
            logger.exception("Unexpected streaming error: %s", exc)
            yield _sse_event("error", {"detail": "An unexpected error occurred while generating the answer."})

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
