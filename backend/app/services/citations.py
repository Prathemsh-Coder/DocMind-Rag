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


def _evidence(content: str, facts: set[str], query: set[str]) -> tuple[int, str]:
    """Center a verbatim window on the best matching sentence or table row."""
    # A repeated question alone ("CEO of X") is not evidence for an answer ("Y").
    novel = facts - query
    numbers = {term for term in novel if term.isdecimal()}
    words = _terms(content)
    if (novel and novel.isdisjoint(words)) or (numbers and numbers.isdisjoint(words)):
        return 0, ""
    best, center = 0, 0
    for span in re.finditer(r"[^\n.!?]+(?:[.!?]+|$)?", content):
        text = span.group()
        terms = _terms(text)
        shared = terms & facts
        if not shared:
            continue
        score = len(shared) + 2 * len(shared - query) + len(terms & query) + 4 * len(shared & numbers)
        if score > best:
            best = score
            # A single line can exceed the display budget.
            anchor = next((m for m in re.finditer(r"\w+", text)
                           if m.group().casefold() in novel), None)
            center = span.start() + (anchor.start() if anchor else len(text) // 2)
    if not best:
        return 0, ""
    start = max(0, min(center - 140, len(content) - 320))
    end = start + 320
    excerpt = ("…" if start else "") + content[start:end].strip() + ("…" if end < len(content) else "")
    return best, excerpt


class CitedAnswer:
    """Shared streaming and non-streaming parser. Hold only an unfinished reference."""

    def __init__(self, chunks: list[dict], question: str):
        self.chunks = chunks
        self._query = _terms(question)
        self.identifiers = SourceIdentifiers(chunks)
        self.citations: list[CitationOut] = []
        self._numbers: dict[int, int] = {}
        self._pending = ""
        self._claim = ""
        self._after_reference = False
        self._claim_sources: set[int] = set()

    def _passage(self, index: int, facts: set[str]) -> tuple[int, str]:
        """Prefer a clearly stronger passage, never switch documents or invent pages."""
        source = self.chunks[index]
        best, excerpt = _evidence(source["content"], facts, self._query)
        original = best
        chosen = index
        for other, chunk in enumerate(self.chunks):
            if other == index or chunk["document_id"] != source["document_id"]:
                continue
            score, alternative = _evidence(chunk["content"], facts, self._query)
            if score > best and (not original or score >= original + 3):
                chosen, best, excerpt = other, score, alternative
        return chosen, excerpt

    def _reference(self, marker: str) -> str:
        label = marker[1:-1].strip(" \t\u200b")
        if marker.startswith("<"):
            return "" if "context_chunk" in label.lower() else marker
        if not _REFERENCE.fullmatch(label):
            return "" if _METADATA.search(label) or marker.startswith("【") else marker

        facts = _terms(self._claim)
        if not facts or "couldn't find an answer" in self._claim.casefold():
            return ""
        result = []
        for raw in dict.fromkeys(re.findall(r"\d+", label)):
            index = int(raw) - 1
            if not 0 <= index < len(self.chunks):
                continue
            index, snippet = self._passage(index, facts)
            if not snippet or index in self._claim_sources:
                continue
            self._claim_sources.add(index)
            chunk = self.chunks[index]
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
                    self._claim_sources.clear()
                    self._after_reference = False
                self._claim = (self._claim + char)[-1000:]
                output.append(char)
        if final and self._pending:
            if not _METADATA.search(self._pending[1:]):
                output.append(self._pending)
            self._pending = ""
        return "".join(output)
