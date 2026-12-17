from unittest.mock import AsyncMock

import pytest

from app.services import rag

pytestmark = pytest.mark.asyncio


def candidates(count=4):
    return [dict(document_id=i // 2, chunk_index=i % 2, content=f"passage {i}") for i in range(count)]


async def test_rescore_promotes_lower_hits_and_filters_neighbors(monkeypatch):
    plan = AsyncMock(return_value={"scores": {"P3": 97, "P4": 50, "P2": 50, "P1": 8}})
    monkeypatch.setattr(rag, "model_json", plan)
    hits, blocked = await rag.rerank("topic", candidates(), 2, 50)
    assert [h["content"] for h in hits] == ["passage 2", "passage 1"]
    assert blocked == {(0, 0)}
    assert [p["doc"] for p in plan.await_args.args[1]["passages"].values()] == [1, 1, 2, 2]


async def test_unrelated_candidates_can_all_fail_threshold(monkeypatch):
    scores = {f"P{i}": 49 for i in range(1, 5)}
    monkeypatch.setattr(rag, "model_json", AsyncMock(return_value={"scores": scores}))
    hits, blocked = await rag.rerank("topic", candidates(), 2, 50)
    assert hits == [] and len(blocked) == 4


@pytest.mark.parametrize("plan", [
    None, {}, {"scores": [1, 2, 3, 4]}, {"scores": {"P1": 100}},
    {"scores": {"P1": 100, "P2": 10, "P3": 20, "P5": 90}},
    {"scores": {"P1": 100, "P2": -1, "P3": 20, "P4": 90}},
    {"scores": {"P1": 100, "P2": True, "P3": 20, "P4": 90}},
])
async def test_invalid_plan_preserves_rrf(monkeypatch, plan):
    monkeypatch.setattr(rag, "model_json", AsyncMock(return_value=plan))
    ranked = candidates()
    assert await rag.rerank("topic", ranked, 2, 50) == (ranked[:2], set())
