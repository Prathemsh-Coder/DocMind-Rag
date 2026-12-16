from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4
from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.db import get_db
from app.main import app

USER_A = AuthenticatedUser(
    id=UUID("11111111-1111-1111-1111-111111111111"),
    email="usera@example.com",
)
USER_B = AuthenticatedUser(
    id=UUID("22222222-2222-2222-2222-222222222222"),
    email="userb@example.com",
)


def _mock_db(doc_count: int = 0, scalar_one_or_none=None):
    session = AsyncMock()
    session.add = MagicMock()
    scalar_result = MagicMock()
    scalar_result.scalar_one_or_none.return_value = scalar_one_or_none
    scalar_result.scalar_one.return_value = doc_count
    session.execute.return_value = scalar_result
    return session


def test_health_supports_get_and_head():
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    client = TestClient(app, raise_server_exceptions=False)
    res_get = client.get("/api/health")
    res_head = client.head("/api/health")
    app.dependency_overrides.clear()
    assert res_get.status_code == 200
    assert res_head.status_code == 200


def test_upload_boundary_just_over_10mb_returns_413():
    settings = get_settings()
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    app.dependency_overrides[get_current_user] = lambda: USER_A
    client = TestClient(app, raise_server_exceptions=False)

    just_over = b"a" * (settings.max_file_size_bytes + 1)
    resp = client.post(
        "/api/documents/upload",
        files={"file": ("boundary_over.txt", just_over, "text/plain")},
    )
    app.dependency_overrides.clear()
    assert resp.status_code == 413


def test_upload_boundary_exact_10mb_passes_size_check():
    settings = get_settings()
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    app.dependency_overrides[get_current_user] = lambda: USER_A
    client = TestClient(app, raise_server_exceptions=False)

    exact_limit = b"a" * settings.max_file_size_bytes
    resp = client.post(
        "/api/documents/upload",
        files={"file": ("exact_10mb.txt", exact_limit, "text/plain")},
    )
    app.dependency_overrides.clear()
    # Size check passes (fails later on MAX_EXTRACTED_CHARS=500k with 413 from extractor, not upload limit,
    # or 413 with 'Extracted text' message rather than 'File exceeds maximum allowed size')
    assert "Extracted text" in resp.json()["detail"]


def test_upload_renamed_exe_as_pdf_returns_415():
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    app.dependency_overrides[get_current_user] = lambda: USER_A
    client = TestClient(app, raise_server_exceptions=False)

    fake_pdf = b"MZ\x90\x00\x03\x00\x00\x00"
    resp = client.post(
        "/api/documents/upload",
        files={"file": ("renamed.pdf", fake_pdf, "application/pdf")},
    )
    app.dependency_overrides.clear()
    assert resp.status_code == 415
    assert "Invalid PDF" in resp.json()["detail"]


def test_upload_renamed_binary_as_txt_returns_415():
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    app.dependency_overrides[get_current_user] = lambda: USER_A
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post(
        "/api/documents/upload",
        files={"file": ("binary_renamed.txt", b"\x89PNG\r\n\x1a\n\x00\x00", "text/plain")},
    )
    app.dependency_overrides.clear()
    assert resp.status_code == 415


def test_upload_quota_exceeded_returns_409():
    settings = get_settings()
    app.dependency_overrides[get_db] = lambda: _mock_db(doc_count=settings.MAX_DOCUMENTS)
    app.dependency_overrides[get_current_user] = lambda: USER_A
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post(
        "/api/documents/upload",
        files={"file": ("over_quota.txt", b"hello", "text/plain")},
    )
    app.dependency_overrides.clear()
    assert resp.status_code == 409


def test_cross_user_delete_returns_404():
    # Simulate DB returning None when User B queries User A's document_id
    app.dependency_overrides[get_db] = lambda: _mock_db(doc_count=0, scalar_one_or_none=None)
    app.dependency_overrides[get_current_user] = lambda: USER_B
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.delete(f"/api/documents/{uuid4()}")
    app.dependency_overrides.clear()
    assert resp.status_code == 404


def test_chat_question_over_2000_chars_returns_422():
    app.dependency_overrides[get_db] = lambda: _mock_db(1)
    app.dependency_overrides[get_current_user] = lambda: USER_A
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post("/api/chat/ask", json={"question": "q" * 2001})
    app.dependency_overrides.clear()
    assert resp.status_code == 422


def test_chat_question_at_exact_2000_chars_accepted():
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    app.dependency_overrides[get_current_user] = lambda: USER_A
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post("/api/chat/ask", json={"question": "q" * 2000})
    app.dependency_overrides.clear()
    assert resp.status_code == 200
    assert resp.json()["grounded"] is False


def test_chat_out_of_scope_question_short_circuits_without_llm():
    app.dependency_overrides[get_db] = lambda: _mock_db(1)
    app.dependency_overrides[get_current_user] = lambda: USER_A
    client = TestClient(app, raise_server_exceptions=False)

    with patch("app.routers.chat.retrieve_relevant_chunks", new=AsyncMock(return_value=[])):
        resp = client.post("/api/chat/ask", json={"question": "Who won the 1998 World Cup?"})
    app.dependency_overrides.clear()
    assert resp.status_code == 200
    assert resp.json()["grounded"] is False
    assert resp.json()["citations"] == []
