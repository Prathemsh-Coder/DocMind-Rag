import os
from unittest.mock import AsyncMock

import pytest

from app.schemas import ChatMessage
from app.services import llm, rewrite

pytestmark = pytest.mark.asyncio
HISTORY = [ChatMessage(role="user", content="Who manages Copper Lantern?"),
           ChatMessage(role="assistant", content="Neel Shah [1].")]


async def test_rewrites_only_followups_and_preserves_comparison(monkeypatch):
    plan = AsyncMock(return_value={"subject": "Copper Lantern"})
    monkeypatch.setattr(rewrite, "retrieval_plan", plan)
    for q in ("What is the IT helpdesk extension?", "Who manages Blue Orbit?"):
        assert await rewrite.retrieval_question(q, HISTORY) == q
    assert await rewrite.retrieval_question("What is its budget?", []) == "What is its budget?"
    plan.assert_not_awaited()
    assert await rewrite.retrieval_question("What is its budget?", HISTORY) == "What is Copper Lantern's budget?"
    question = "How much higher is Blue Orbit than this project?"
    assert await rewrite.retrieval_question(question, HISTORY) == "How much higher is Blue Orbit than Copper Lantern?"


@pytest.mark.parametrize("result", ['{"subject":"Made Up"}', '{}', 'bad JSON', '[]', '{"subject":42}'])
async def test_bad_rewrite_keeps_the_original_question(monkeypatch, result):
    q = "What is its budget?"
    monkeypatch.setattr(llm, "_complete", AsyncMock(return_value=result))
    assert await rewrite.retrieval_question(q, HISTORY) == q


async def test_timeout_does_not_retry_or_block_search(monkeypatch):
    provider = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(llm, "_complete", provider)
    assert await rewrite.retrieval_question("What is its budget?", HISTORY) == "What is its budget?"
    provider.assert_awaited_once()


@pytest.mark.skipif(os.getenv("RUN_LIVE_RAG_TESTS") != "1", reason="Requires a live chat provider")
async def test_live_resolves_project_not_manager():
    query = await rewrite.retrieval_question("What is its budget?", HISTORY)
    assert "Copper Lantern" in query and "budget" in query
