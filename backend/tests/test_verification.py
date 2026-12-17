import json
import os
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.db import get_db
from app.main import app
from app.routers import chat
from app.services import llm
from app.services.citations import CitedAnswer


def source():
    return dict(document_id=uuid4(), filename="handbook.txt", page_number=None,
                content="Full-time employees receive 17 leave days.", chunk_index=0, similarity=.87)


@pytest.mark.parametrize("endpoint", ["ask", "stream"])
@pytest.mark.parametrize("verdict", [None, {"supported": "false"}, {"supported": False}, {"supported": True}])
def test_strict_mode_withholds_unverified_drafts(monkeypatch, endpoint, verdict):
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one.return_value = True
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: AuthenticatedUser(uuid4()))
    monkeypatch.setattr(get_settings(), "VERIFY_CLAIMS", True)
    monkeypatch.setattr(chat, "retrieve_relevant_chunks", AsyncMock(return_value=[source()]))
    monkeypatch.setattr(chat, "generate_answer", AsyncMock(return_value="Employees receive 17 days [S1]."))
    verify = AsyncMock(return_value=verdict)
    monkeypatch.setattr(llm, "model_json", verify)
    response = TestClient(app).post("/api/chat/" + endpoint, json={"question": "Leave allowance?"})
    assert response.status_code == 200
    assert verify.await_args.args[1]["excerpts"] == {"1": source()["content"]}
    if endpoint == "stream":
        token, sources, done = [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]
        result = dict(answer=token["token"], **sources, **done)
    else:
        result = response.json()
    approved = verdict == {"supported": True}
    assert result["grounded"] is approved and bool(result["citations"]) is approved
    assert ("Employees receive" in response.text) is approved
    assert ("couldn't verify" in result["answer"]) is not approved


@pytest.mark.skipif(os.getenv("RUN_LIVE_RAG_TESTS") != "1", reason="Requires a live chat provider")
@pytest.mark.asyncio
async def test_live_verifier_distinguishes_supported_and_contradicted_claims():
    question = "What is the leave allowance?"
    cited = CitedAnswer([source()], question)
    text = cited.feed("Full-time employees receive 17 days [S1].", final=True)
    assert await llm.claims_supported(question, text, cited.citations)
    assert not await llm.claims_supported(question, text.replace("17", "29"), cited.citations)
