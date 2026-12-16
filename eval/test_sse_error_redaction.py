"""SSE error frame redaction: fixed error_code + generic message + request_id, no raw exception text."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api.deps import get_chat_service  # noqa: E402
from app.api.routers.chat_router import SSE_ERROR_MESSAGE, chat_router  # noqa: E402
from app.core.middleware import RequestIDMiddleware  # noqa: E402

SENSITIVE = "connection refused mysql://root:supersecret@10.0.0.5:13307/dw SELECT * FROM fact_order"


class _BoomChatService:
    async def stream_chat(self, query, thread_id=None):
        if False:  # pragma: no cover - make this an async generator
            yield {}
        raise RuntimeError(SENSITIVE)


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(chat_router)
    app.add_middleware(RequestIDMiddleware)
    app.dependency_overrides[get_chat_service] = lambda: _BoomChatService()
    return TestClient(app)


def _frames(text: str) -> list[dict]:
    frames = []
    for line in text.splitlines():
        if line.startswith("data:"):
            frames.append(json.loads(line[len("data:"):].strip()))
    return frames


def test_sse_error_frame_redacts_exception_and_keeps_request_id():
    client = _client()
    resp = client.post("/api/query", json={"query": "test"}, headers={"X-Request-ID": "req-test-123"})
    assert resp.status_code == 200
    assert resp.headers["X-Request-ID"] == "req-test-123"

    frames = _frames(resp.text)
    assert len(frames) == 1
    frame = frames[0]
    assert frame["error_code"] == "db_connection_error"
    assert frame["message"] == SSE_ERROR_MESSAGE
    assert frame["request_id"] == "req-test-123"
    for leaked in ("mysql://", "supersecret", "10.0.0.5", "SELECT", "fact_order", "RuntimeError", "connection refused"):
        assert leaked not in resp.text


def test_sse_error_frame_generates_request_id_when_header_absent():
    client = _client()
    resp = client.post("/api/query", json={"query": "test"})
    assert resp.status_code == 200
    frames = _frames(resp.text)
    assert len(frames) == 1
    assert frames[0]["request_id"] == resp.headers["X-Request-ID"]
    assert frames[0]["message"] == SSE_ERROR_MESSAGE
