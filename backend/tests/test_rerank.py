from unittest.mock import AsyncMock

import pytest

from app.services import rag

pytestmark = pytest.mark.asyncio


def candidates(count=4):
    return [dict(document_id=i // 2, chunk_index=i % 2, content=f"passage {i}") for i in range(count)]


async def test_rescore_promotes_lower_hits_and_filters_neighbors(monkeypatch):
    plan = AsyncMock(return_value={"scores": [8, 50, 97, 50]})
    monkeypatch.setattr(rag, "retrieval_plan", plan)
    hits, blocked = await rag.rerank("topic", candidates(), 2, 50)
    assert [h["content"] for h in hits] == ["passage 2", "passage 1"]
    assert blocked == {(0, 0)}
    assert [p["doc"] for p in plan.await_args.args[1]["passages"]] == [1, 1, 2, 2]


async def test_unrelated_candidates_can_all_fail_threshold(monkeypatch):
    monkeypatch.setattr(rag, "retrieval_plan", AsyncMock(return_value={"scores": [49] * 4}))
    hits, blocked = await rag.rerank("topic", candidates(), 2, 50)
    assert hits == [] and len(blocked) == 4


@pytest.mark.parametrize("plan", [None, {}, {"scores": [1]}, {"scores": [100, -1, 23, 95]},
                                  {"scores": [1, 2, 3, True]}, {"scores": "1234"}])
async def test_invalid_plan_preserves_rrf(monkeypatch, plan):
    monkeypatch.setattr(rag, "retrieval_plan", AsyncMock(return_value=plan))
    ranked = candidates()
    assert await rag.rerank("topic", ranked, 2, 50) == (ranked[:2], set())
