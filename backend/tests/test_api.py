from unittest.mock import AsyncMock, MagicMock
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_db
from app.main import app


def _mock_db(doc_count: int = 0):
    session = AsyncMock()
    scalar_result = MagicMock()
    scalar_result.scalar_one_or_none.return_value = None
    scalar_result.scalar_one.return_value = doc_count
    session.execute.return_value = scalar_result
    return session


def test_upload_oversized_file_returns_413():
    settings = get_settings()
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    client = TestClient(app, raise_server_exceptions=False)

    oversized = b"x" * (settings.max_file_size_bytes + 1024)
    resp = client.post(
        "/api/documents/upload",
        files={"file": ("huge.txt", oversized, "text/plain")},
    )
    app.dependency_overrides.clear()
    assert resp.status_code == 413


def test_upload_empty_file_returns_400():
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post(
        "/api/documents/upload",
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    app.dependency_overrides.clear()
    assert resp.status_code == 400


def test_upload_unsupported_extension_returns_415():
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post(
        "/api/documents/upload",
        files={"file": ("image.png", b"\x89PNG\r\n\x1a\n", "image/png")},
    )
    app.dependency_overrides.clear()
    assert resp.status_code == 415


def test_chat_blank_question_returns_422():
    app.dependency_overrides[get_db] = lambda: _mock_db(1)
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post("/api/chat/ask", json={"question": "   "})
    app.dependency_overrides.clear()
    assert resp.status_code == 422


def test_chat_no_documents_returns_ungrounded_message():
    app.dependency_overrides[get_db] = lambda: _mock_db(0)
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post("/api/chat/ask", json={"question": "What is the refund policy?"})
    app.dependency_overrides.clear()
    assert resp.status_code == 200
    data = resp.json()
    assert data["grounded"] is False
    assert data["citations"] == []
    assert "upload" in data["answer"].lower()
