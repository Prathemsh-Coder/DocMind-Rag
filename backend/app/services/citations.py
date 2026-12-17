"""Bind model references to request-local sources, never to model-supplied metadata."""
import re

from app.schemas import CitationOut
from app.services.identifiers import SourceIdentifiers

_STOP = set("a an and are as at be by for from has in is it of on or per the this to was what who with".split())
_REFERENCE = re.compile(r"(?:S?\d{1,4})(?:\s*[,;]\s*S?\d{1,4})*", re.I)
_METADATA = re.compile(r"\.(?:pdf|docx?|txt|md)\b|context_chunk|\bp(?:age)?\.\s*|^S\d|^source\b", re.I)
_OPEN = {"[": "]", "【": "】", "<": ">"}


def _terms(text: str) -> set[str]:
    text = re.sub(r"(?<=\d),(?=\d)", "", text.casefold())
    return set(re.findall(r"\w+", text)) - _STOP


def evidence_excerpt(content: str, claim: str, question: str) -> str | None:
    """Center a verbatim window on the best matching sentence or table row."""
    facts, query = _terms(claim), _terms(question)
    if not facts or "couldn't find an answer" in claim.casefold():
        return None
    # A repeated question alone ("CEO of X") is not evidence for an answer ("Y").
    novel = facts - query
    if novel and novel.isdisjoint(_terms(content)):
        return None
    best, center = 0, 0
    for span in re.finditer(r"[^\n.!?]+(?:[.!?]+|$)?", content):
        text = span.group()
        terms = _terms(text)
        shared = terms & facts
        if not shared:
            continue
        score = len(shared) + 2 * len(shared - query) + len(terms & query)
        if score > best:
            best = score
            # A single line can exceed the display budget.
            anchor = next((m for m in re.finditer(r"\w+", text)
                           if m.group().casefold() in novel), None)
            center = span.start() + (anchor.start() if anchor else len(text) // 2)
    if not best:
        return None
    start = max(0, min(center - 140, len(content) - 320))
    end = start + 320
    return ("…" if start else "") + content[start:end].strip() + ("…" if end < len(content) else "")


class CitedAnswer:
    """Shared streaming and non-streaming parser. Hold only an unfinished reference."""

    def __init__(self, chunks: list[dict], question: str):
        self.chunks = chunks
        self.question = question
        self.identifiers = SourceIdentifiers(chunks)
        self.citations: list[CitationOut] = []
        self._numbers: dict[int, int] = {}
        self._pending = ""
        self._claim = ""
        self._after_reference = False

    def _reference(self, marker: str) -> str:
        label = marker[1:-1].strip(" \t\u200b")
        if marker.startswith("<"):
            return "" if "context_chunk" in label.lower() else marker
        if not _REFERENCE.fullmatch(label):
            return "" if _METADATA.search(label) or marker.startswith("【") else marker

        result = []
        for raw in dict.fromkeys(re.findall(r"\d+", label)):
            index = int(raw) - 1
            if not 0 <= index < len(self.chunks):
                continue
            chunk = self.chunks[index]
            snippet = evidence_excerpt(chunk["content"], self._claim, self.question)
            if not snippet:
                continue
            if index not in self._numbers:
                self.citations.append(CitationOut(
                    document_id=chunk["document_id"], filename=chunk["filename"],
                    page_number=chunk["page_number"], chunk_index=chunk["chunk_index"],
                    score=round(chunk["similarity"], 3), adjacent=chunk.get("adjacent", False),
                    snippet=snippet,
                ))
                self._numbers[index] = len(self.citations)
            result.append(f"[{self._numbers[index]}]")
        self._after_reference = True
        return "".join(result)

    def feed(self, delta: str, *, final: bool = False) -> str:
        text = self.identifiers.feed(delta)
        if final:
            text += self.identifiers.flush()
        output = []
        for char in text:
            if self._pending == "<" and char not in "cC/":
                output.append("<")
                self._pending = ""
            if self._pending:
                self._pending += char
                if char == _OPEN[self._pending[0]]:
                    output.append(self._reference(self._pending))
                    self._pending = ""
                elif char == "\n" or len(self._pending) >= 256:
                    output.append(self._pending)
                    self._pending = ""
            elif char in _OPEN:
                self._pending = char
            else:
                if self._after_reference and char.isalnum():
                    self._claim = ""
                    self._after_reference = False
                self._claim = (self._claim + char)[-1000:]
                output.append(char)
        if final and self._pending:
            if not _METADATA.search(self._pending[1:]):
                output.append(self._pending)
            self._pending = ""
        return "".join(output)
