from dataclasses import dataclass


@dataclass
class TextChunk:
    chunk_index: int
    page_number: int | None
    content: str
    char_count: int


_SEPARATORS = ["\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " "]


def chunk_pages(
    pages: list[tuple[int | None, str]],
    chunk_size: int = 800,
    chunk_overlap: int = 150,
) -> list[TextChunk]:
    """Chunk extracted pages into overlapping, citation-aware segments."""
    if not 0 <= chunk_overlap < chunk_size:
        raise ValueError("Require 0 <= chunk_overlap < chunk_size")

    chunks: list[TextChunk] = []

    for page_number, page_text in pages:
        cleaned = page_text.strip()
        if not cleaned:
            continue

        # Slice the original text so punctuation and IDs survive hard boundaries.
        # Each step adds up to chunk_size NEW characters plus the prior tail.
        cursor = 0
        while cursor < len(cleaned):
            end = min(cursor + chunk_size, len(cleaned))
            if end < len(cleaned):
                # Prefer a natural break, but never produce tiny increments.
                lower = cursor + chunk_size // 2
                for sep in _SEPARATORS:
                    pos = cleaned.rfind(sep, lower, end)
                    if pos >= 0:
                        end = pos + len(sep)
                        break
            content = cleaned[max(0, cursor - chunk_overlap):end]
            if content.strip():
                chunks.append(TextChunk(len(chunks), page_number, content, len(content)))
            cursor = end

    return chunks
