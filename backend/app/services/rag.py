from uuid import UUID
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Document, DocumentChunk
from app.schemas import CitationOut
from app.services.embeddings import embed_texts


async def retrieve_relevant_chunks(
    db: AsyncSession,
    question: str,
    owner_id: UUID,
    document_ids: list[UUID] | None = None,
) -> list[dict]:
    """Hybrid search combining pgvector cosine similarity and Postgres FTS via RRF."""
    settings = get_settings()
    top_k = settings.TOP_K_CHUNKS
    candidate_limit = top_k * 3

    [query_embedding] = await embed_texts([question])

    # 1. Vector similarity search
    distance_expr = DocumentChunk.embedding.cosine_distance(query_embedding)
    similarity_expr = (1.0 - distance_expr).label("similarity")

    vec_stmt = (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            Document.filename,
            DocumentChunk.page_number,
            DocumentChunk.chunk_index,
            DocumentChunk.content,
            similarity_expr,
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.owner_id == owner_id)
        .where(Document.status == "ready")
        .where(1.0 - distance_expr >= settings.MIN_SIMILARITY_SCORE)
        .order_by(distance_expr.asc())
        .limit(candidate_limit)
    )
    if document_ids:
        vec_stmt = vec_stmt.where(DocumentChunk.document_id.in_(document_ids))

    vec_rows = (await db.execute(vec_stmt)).all()

    # 2. Full-text keyword search (catches exact IDs, acronyms, rare terms)
    ts_query = func.plainto_tsquery("english", question)
    ts_vec = func.to_tsvector("english", DocumentChunk.content)
    fts_rank = func.ts_rank(ts_vec, ts_query).label("fts_rank")

    fts_stmt = (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            Document.filename,
            DocumentChunk.page_number,
            DocumentChunk.chunk_index,
            DocumentChunk.content,
            fts_rank,
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.owner_id == owner_id)
        .where(Document.status == "ready")
        .where(ts_vec.op("@@")(ts_query))
        .order_by(fts_rank.desc())
        .limit(candidate_limit)
    )
    if document_ids:
        fts_stmt = fts_stmt.where(DocumentChunk.document_id.in_(document_ids))

    fts_rows = (await db.execute(fts_stmt)).all()

    # 3. Reciprocal Rank Fusion (k=60)
    rrf_k = 60
    fused: dict[UUID, dict] = {}

    for rank, row in enumerate(vec_rows, start=1):
        fused[row.id] = {
            "id": row.id,
            "document_id": row.document_id,
            "filename": row.filename,
            "page_number": row.page_number,
            "chunk_index": row.chunk_index,
            "content": row.content,
            "similarity": float(row.similarity),
            "rrf_score": 1.0 / (rrf_k + rank),
        }

    for rank, row in enumerate(fts_rows, start=1):
        if row.id in fused:
            fused[row.id]["rrf_score"] += 1.0 / (rrf_k + rank)
        else:
            fused[row.id] = {
                "id": row.id,
                "document_id": row.document_id,
                "filename": row.filename,
                "page_number": row.page_number,
                "chunk_index": row.chunk_index,
                "content": row.content,
                "similarity": float(min(0.99, row.fts_rank)),
                "rrf_score": 1.0 / (rrf_k + rank),
            }

    ranked = sorted(fused.values(), key=lambda x: x["rrf_score"], reverse=True)
    return ranked[:top_k]


def to_citations(chunks: list[dict]) -> list[CitationOut]:
    return [
        CitationOut(
            document_id=c["document_id"],
            filename=c["filename"],
            page_number=c["page_number"],
            chunk_index=c["chunk_index"],
            score=round(c["similarity"], 3),
            snippet=c["content"][:220] + ("..." if len(c["content"]) > 220 else ""),
        )
        for c in chunks
    ]
