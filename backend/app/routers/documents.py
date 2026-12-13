import hashlib
import logging
from uuid import UUID
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.db import get_db
from app.models import Document, DocumentChunk
from app.rate_limit import SlidingWindowRateLimiter, get_client_ip
from app.schemas import DocumentListOut, DocumentOut
from app.services.chunker import chunk_pages
from app.services.embeddings import ProviderConfigError, UpstreamProviderError, embed_texts
from app.services.extractor import FileValidationError, extract_document

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/documents", tags=["documents"])

_settings = get_settings()
_upload_limiter = SlidingWindowRateLimiter(
    max_requests=_settings.UPLOAD_RATE_LIMIT_PER_MIN, window_seconds=60
)


async def _read_upload_with_limit(file: UploadFile, max_bytes: int) -> bytes:
    """Stream upload in 1MB chunks to enforce max_bytes even if Content-Length is missing/spoofed."""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024  # 1 MB

    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            max_mb = max_bytes // (1024 * 1024)
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File exceeds maximum allowed size of {max_mb} MB.",
            )
        chunks.append(chunk)

    return b"".join(chunks)


@router.get("", response_model=DocumentListOut)
async def list_documents(
    user: AuthenticatedUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DocumentListOut:
    settings = get_settings()
    rows = (
        await db.execute(
            select(Document)
            .where(Document.owner_id == user.id)
            .order_by(Document.created_at.desc())
        )
    ).scalars().all()
    return DocumentListOut(
        documents=[DocumentOut.model_validate(d) for d in rows],
        total=len(rows),
        max_documents=settings.MAX_DOCUMENTS,
    )


@router.post("/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    user: AuthenticatedUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DocumentOut:
    _upload_limiter.check(f"{user.id}:{get_client_ip(request)}")
    settings = get_settings()

    # Early reject via Content-Length if present
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit():
        # Allow small multipart boundary overhead (+64 KB)
        if int(content_length) > settings.max_file_size_bytes + 65_536:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Request exceeds maximum file size of {settings.MAX_FILE_SIZE_MB} MB.",
            )

    raw_bytes = await _read_upload_with_limit(file, settings.max_file_size_bytes)
    sha256_hash = hashlib.sha256(raw_bytes).hexdigest()

    # Per-user deduplication check
    existing = (
        await db.execute(
            select(Document).where(
                Document.owner_id == user.id,
                Document.sha256_hash == sha256_hash,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.status == "ready":
            out = DocumentOut.model_validate(existing)
            out.deduplicated = True
            return out
        # Clean up previous failed/stuck attempt before retrying
        await db.delete(existing)
        await db.commit()

    # Per-user document quota check
    doc_count = (
        await db.execute(
            select(func.count(Document.id)).where(Document.owner_id == user.id)
        )
    ).scalar_one()
    if doc_count >= settings.MAX_DOCUMENTS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Document limit reached ({settings.MAX_DOCUMENTS}). Delete an existing document before uploading another.",
        )

    # Validate file type, magic bytes, and extract text
    try:
        extracted = extract_document(
            raw_filename=file.filename,
            data=raw_bytes,
            max_extracted_chars=settings.MAX_EXTRACTED_CHARS,
        )
    except FileValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    chunks = chunk_pages(
        extracted.pages,
        chunk_size=settings.CHUNK_SIZE,
        chunk_overlap=settings.CHUNK_OVERLAP,
    )
    if not chunks:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Document produced 0 text chunks after processing.",
        )

    # Generate embeddings before writing chunks
    try:
        embeddings = await embed_texts([c.content for c in chunks])
    except ProviderConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except UpstreamProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc

    doc = Document(
        owner_id=user.id,
        filename=extracted.filename,
        content_type=extracted.content_type,
        file_size_bytes=len(raw_bytes),
        sha256_hash=sha256_hash,
        status="ready",
        page_count=extracted.page_count,
        chunk_count=len(chunks),
    )
    db.add(doc)
    await db.flush()

    db.add_all(
        [
            DocumentChunk(
                document_id=doc.id,
                chunk_index=c.chunk_index,
                page_number=c.page_number,
                content=c.content,
                char_count=c.char_count,
                embedding=vec,
            )
            for c, vec in zip(chunks, embeddings, strict=True)
        ]
    )
    await db.commit()
    await db.refresh(doc)

    logger.info(
        "Indexed document '%s' (%d bytes, %d chunks).",
        doc.filename,
        doc.file_size_bytes,
        doc.chunk_count,
    )
    return DocumentOut.model_validate(doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    doc = (
        await db.execute(
            select(Document).where(
                Document.id == document_id,
                Document.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found."
        )
    await db.delete(doc)
    await db.commit()
