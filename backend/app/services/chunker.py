from dataclasses import dataclass


@dataclass
class TextChunk:
    chunk_index: int
    page_number: int | None
    content: str
    char_count: int


_SEPARATORS = ["\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " ", ""]


def _split_recursive(text: str, chunk_size: int, separators: list[str]) -> list[str]:
    """Split text recursively using the coarsest separator that produces <= chunk_size pieces."""
    if len(text) <= chunk_size:
        return [text]

    sep = separators[0] if separators else ""
    rest_seps = separators[1:] if len(separators) > 1 else [""]

    if sep == "":
        return [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]

    parts = text.split(sep)
    if len(parts) == 1:
        return _split_recursive(text, chunk_size, rest_seps)

    segments: list[str] = []
    current = ""
    for part in parts:
        candidate = f"{current}{sep}{part}" if current else part
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            if current:
                segments.append(current)
            if len(part) > chunk_size:
                segments.extend(_split_recursive(part, chunk_size, rest_seps))
                current = ""
            else:
                current = part
    if current:
        segments.append(current)

    return segments


def chunk_pages(
    pages: list[tuple[int | None, str]],
    chunk_size: int = 800,
    chunk_overlap: int = 150,
) -> list[TextChunk]:
    """Chunk extracted pages into overlapping, citation-aware segments."""
    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be smaller than chunk_size")

    chunks: list[TextChunk] = []
    chunk_idx = 0

    for page_number, page_text in pages:
        cleaned = page_text.strip()
        if not cleaned:
            continue

        raw_segments = _split_recursive(cleaned, chunk_size, _SEPARATORS)

        # Apply character overlap between consecutive segments on the same page
        prev_tail = ""
        for seg in raw_segments:
            seg = seg.strip()
            if not seg:
                continue

            if prev_tail and len(prev_tail) + 1 + len(seg) <= chunk_size + chunk_overlap:
                combined = f"{prev_tail} {seg}".strip()
            else:
                combined = seg

            chunks.append(
                TextChunk(
                    chunk_index=chunk_idx,
                    page_number=page_number,
                    content=combined,
                    char_count=len(combined),
                )
            )
            chunk_idx += 1
            prev_tail = seg[-chunk_overlap:] if chunk_overlap > 0 else ""

    return chunks
