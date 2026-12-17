from uuid import uuid4

import pytest

from app.services.citations import CitedAnswer


def source(text, page=None):
    return dict(content=text, filename="notes.txt", document_id=uuid4(),
                page_number=page, similarity=0.72, chunk_index=3)


@pytest.mark.parametrize("split", [False, True])
def test_local_references_are_renumbered_and_excerpt_matches_evidence(split):
    chunks = [source("Project Atlas belongs to Lena.", 4),
              source("Unrelated header. " * 35 + "Silver Fern | 180,000 | Isha Rao\n", None),
              source("Cafeteria hours and menu.")]
    chunks[1]["adjacent"] = True
    cited = CitedAnswer(chunks, "Who owns Silver Fern and Atlas?")
    raw = "Isha Rao manages Silver Fern [S2][S3]. Lena owns Atlas [S1]. Isha Rao [S2]."
    tokens = list(raw) if split else [raw]
    answer = "".join(cited.feed(t) for t in tokens) + cited.feed("", final=True)
    assert answer == "Isha Rao manages Silver Fern [1]. Lena owns Atlas [2]. Isha Rao [1]."
    assert [c.document_id for c in cited.citations] == [chunks[1]["document_id"], chunks[0]["document_id"]]
    first, second = cited.citations
    assert first.page_number is None and first.adjacent and second.page_number == 4
    assert "Silver Fern | 180,000 | Isha Rao" in first.snippet
    assert len(first.snippet) <= 322


@pytest.mark.parametrize("marker", [
    "[S0]", "[S999]", "[S1, p.5]", "【notes.txt, p.n/a】", "[other.pdf, p.2]",
    '<context_chunk index="1">', "[S123",
])
def test_invalid_references_do_not_leak(marker):
    cited = CitedAnswer([source("Annual leave is 18 days.")], "Leave?")
    assert cited.feed("18 days" + marker, final=True) == "18 days"
    assert not cited.citations


def test_no_support_no_citation_and_plain_markdown_is_preserved():
    cited = CitedAnswer([source("CEO of Echo is Mira")], "Who is CEO of Echo?")
    assert cited.feed("CEO of Echo is Fred[S1]", final=True) == "CEO of Echo is Fred"
    assert not cited.citations
    cited = CitedAnswer([source("Limit 18")], "Limit?")
    assert cited.feed("12 < 18 [S1]", final=True) == "12 < 18 [1]"
    cited = CitedAnswer([source("Annual leave is 18 days.")], "CEO?")
    assert cited.feed("Mira [S1] and [link](https://example.org)", final=True) == "Mira  and [link](https://example.org)"
    assert not cited.citations
    cited = CitedAnswer([source("An answer in the uploaded documents")], "Revenue?")
    cited.feed("I couldn't find an answer to that in the uploaded documents. [S1]", final=True)
    assert not cited.citations
