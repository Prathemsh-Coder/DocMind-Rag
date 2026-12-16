import hashlib
import json
import logging
import math
import struct
from uuid import UUID
from redis.asyncio import Redis
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Document, DocumentChunk
from app.rate_limit import REDIS_ERRORS
from app.schemas import CitationOut
from app.services.embeddings import embed_texts

logger = logging.getLogger(__name__)


async def query_embedding(question: str, owner_id: UUID, redis: Redis | None) -> list[float]:
    """Cache only the query vector. Retrieval still checks the current document scope."""
    settings = get_settings()
    ttl = settings.QUERY_CACHE_TTL_SECONDS
    if redis is None or not ttl:
        return (await embed_texts([question]))[0]

    provider = settings.EMBEDDING_PROVIDER
    model = getattr(settings, provider.upper() + "_EMBEDDING_MODEL")
    dimensions = settings.EMBEDDING_DIMENSIONS
    identity = json.dumps([str(owner_id), provider, model, dimensions, question])
    key = "docmind:query:v1:" + hashlib.sha256(identity.encode()).hexdigest()
    # pgvector stores float32 values. Never deserialize executable objects.
    codec = struct.Struct(f"<{dimensions}f")
    try:
        cached = await redis.get(key)
    except REDIS_ERRORS:
        logger.warning("Query cache read unavailable")
        return (await embed_texts([question]))[0]
    if isinstance(cached, bytes) and len(cached) == codec.size:
        values = codec.unpack(cached)
        if any(values) and all(map(math.isfinite, values)):
            return list(values)

    [vector] = await embed_texts([question])
    try:
        await redis.set(key, codec.pack(*vector), ex=ttl)
    except REDIS_ERRORS:
        logger.warning("Query cache write unavailable")
    return vector


async def retrieve_relevant_chunks(
    db: AsyncSession,
    question: str,
    owner_id: UUID,
    document_ids: list[UUID] | None = None,
    redis: Redis | None = None,
) -> list[dict]:
    """Hybrid search combining pgvector cosine similarity and Postgres FTS via RRF."""
    settings = get_settings()
    top_k = settings.TOP_K_CHUNKS
    candidate_limit = top_k * 3

    vector = await query_embedding(question, owner_id, redis)

    # 1. Vector similarity search
    distance_expr = DocumentChunk.embedding.cosine_distance(vector)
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
    seeds = ranked[:top_k]
    if not seeds:
        return []

    # The compound index supports one lookup for all adjacent positions.
    positions = {(hit["document_id"], hit["chunk_index"]) for hit in seeds}
    wanted = {
        (doc_id, index + offset)
        for doc_id, index in positions
        for offset in (-1, 1)
        if index + offset >= 0
    } - positions
    neighbors = {}
    if wanted:
        stmt = (
            select(
                DocumentChunk.id, DocumentChunk.document_id, Document.filename,
                DocumentChunk.page_number, DocumentChunk.chunk_index,
                DocumentChunk.content, similarity_expr,
            )
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(Document.owner_id == owner_id, Document.status == "ready")
            .where(tuple_(DocumentChunk.document_id, DocumentChunk.chunk_index).in_(wanted))
        )
        neighbors = {
            (row.document_id, row.chunk_index): dict(row._mapping, adjacent=True)
            for row in (await db.execute(stmt)).all()
        }
    return _assemble_context(seeds, neighbors, settings.MAX_CONTEXT_CHARS)


def _assemble_context(seeds: list[dict], neighbors: dict, budget: int) -> list[dict]:
    """Reserve space for direct matches first, then expand in rank order."""
    selected = {}
    for hit in seeds:
        if len(hit["content"]) <= budget:
            selected[hit["document_id"], hit["chunk_index"]] = hit
            budget -= len(hit["content"])
    for doc_id, index in list(selected):
        for key in ((doc_id, index - 1), (doc_id, index + 1)):
            neighbor = neighbors.get(key)
            if key not in selected and neighbor and len(neighbor["content"]) <= budget:
                selected[key] = neighbor
                budget -= len(neighbor["content"])

    # Keep contiguous runs together in reading order, best-ranked run first.
    result = []
    for hit in seeds:
        doc_id, index = hit["document_id"], hit["chunk_index"]
        if (doc_id, index) not in selected:
            continue
        while (doc_id, index - 1) in selected:
            index -= 1
        while (doc_id, index) in selected:
            result.append(selected.pop((doc_id, index)))
            index += 1
    return result


def to_citations(chunks: list[dict]) -> list[CitationOut]:
    return [
        CitationOut(
            document_id=c["document_id"],
            filename=c["filename"],
            page_number=c["page_number"],
            chunk_index=c["chunk_index"],
            score=round(c["similarity"], 3),
            adjacent=c.get("adjacent", False),
            snippet=c["content"][:220] + ("..." if len(c["content"]) > 220 else ""),
        )
        for c in chunks
    ]
