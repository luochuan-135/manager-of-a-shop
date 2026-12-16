"""可选安全中间件（JWT + 限流）聚焦单测（纯 ASGI，无 LLM / DB 调用）。

覆盖：prod 默认开启、显式关闭、开启后 401/200、无效/过期 Token、白名单 (healthz/readyz/static)、
prod 下 /docs 也需鉴权、dev 下 /docs 放行、限流 429、缺 JWT_SECRET 启动报错。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import security_middleware as sm  # noqa: E402

SECRET = "unit-test-secret"
_ENV_KEYS = ("SECURITY_ENABLED", "JWT_SECRET", "APP_ENV", "RATE_LIMIT_PER_MINUTE",
             "REDIS_URL", "TRUST_PROXY", "JWT_EXPIRE_MINUTES", "APP_API_TOKEN")


@pytest.fixture(autouse=True)
def _clean_security_env(monkeypatch):
    for name in _ENV_KEYS:
        monkeypatch.delenv(name, raising=False)
    yield


def _build_app() -> FastAPI:
    app = FastAPI()

    @app.post("/api/query")
    async def query():
        return {"ok": True}

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz():
        return {"status": "ok"}

    @app.get("/docs")
    async def docs():
        return {"docs": True}

    @app.get("/openapi.json")
    async def openapi():
        return {"openapi": "x"}

    @app.get("/static/a.js")
    async def static_js():
        return {"js": True}

    return app


def _enable(monkeypatch, **extra) -> None:
    monkeypatch.setenv("SECURITY_ENABLED", "1")
    monkeypatch.setenv("JWT_SECRET", SECRET)
    for key, value in extra.items():
        monkeypatch.setenv(key, value)


def _client(app: FastAPI) -> TestClient:
    return TestClient(app)


def test_prod_default_enables_when_only_secret_present(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)
    app = _build_app()
    assert sm.add_security_middleware(app, app_env="prod") is True
    assert _client(app).post("/api/query").status_code == 401


def test_explicit_disable_keeps_query_open(monkeypatch):
    monkeypatch.setenv("SECURITY_ENABLED", "0")
    app = _build_app()
    assert sm.add_security_middleware(app, app_env="prod") is False
    assert _client(app).post("/api/query").status_code == 200


def test_prod_default_missing_secret_fails_closed(monkeypatch):
    # SECURITY_ENABLED 也不设：prod 默认启用 → 缺 JWT_SECRET 必须抛错，不能退回开放。
    app = _build_app()
    with pytest.raises(RuntimeError):
        sm.add_security_middleware(app, app_env="prod")


def test_enabled_without_secret_fails_closed_even_in_dev(monkeypatch):
    monkeypatch.setenv("SECURITY_ENABLED", "1")
    with pytest.raises(RuntimeError):
        sm.add_security_middleware(_build_app(), app_env="dev")


def test_enabled_requires_bearer_token(monkeypatch):
    _enable(monkeypatch)
    app = _build_app()
    assert sm.add_security_middleware(app, app_env="prod") is True
    client = _client(app)

    resp = client.post("/api/query")
    assert resp.status_code == 401
    assert resp.headers.get("www-authenticate") == "Bearer"

    token = sm.issue_token("alice", SECRET, ttl_minutes=120)
    ok = client.post("/api/query", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200
    assert ok.headers.get("x-auth-subject") == "alice"


def test_invalid_and_expired_tokens_are_401(monkeypatch):
    _enable(monkeypatch)
    app = _build_app()
    sm.add_security_middleware(app, app_env="prod")
    client = _client(app)

    bad = [
        "",
        "Bearer not-a-jwt",
        f"Bearer {sm.issue_token('alice', 'wrong-secret')}",
        f"Bearer {sm.issue_token('alice', SECRET, ttl_minutes=-1)}",
        f"Basic {sm.issue_token('alice', SECRET)}",
    ]
    for header in bad:
        headers = {"Authorization": header} if header else {}
        assert client.post("/api/query", headers=headers).status_code == 401, header


def test_health_probes_and_static_are_exempt_but_docs_protected_in_prod(monkeypatch):
    _enable(monkeypatch)
    app = _build_app()
    sm.add_security_middleware(app, app_env="prod")
    client = _client(app)

    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200
    assert client.get("/static/a.js").status_code == 200
    assert client.get("/docs").status_code == 401
    assert client.get("/openapi.json").status_code == 401

    token = sm.issue_token("alice", SECRET)
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/docs", headers=headers).status_code == 200
    assert client.get("/openapi.json", headers=headers).status_code == 200


def test_docs_are_exempt_only_in_dev_env(monkeypatch):
    _enable(monkeypatch, APP_ENV="dev")
    app = _build_app()
    sm.add_security_middleware(app, app_env="dev")
    client = _client(app)
    assert client.get("/docs").status_code == 200
    assert client.post("/api/query").status_code == 401


def test_prod_missing_jwt_secret_fails_closed(monkeypatch):
    monkeypatch.setenv("SECURITY_ENABLED", "1")
    with pytest.raises(RuntimeError):
        sm.add_security_middleware(_build_app(), app_env="prod")


def test_rate_limit_returns_429_per_subject(monkeypatch):
    _enable(monkeypatch, RATE_LIMIT_PER_MINUTE="2")
    app = _build_app()
    sm.add_security_middleware(app, app_env="prod")
    client = _client(app)

    alice = {"Authorization": f"Bearer {sm.issue_token('alice', SECRET)}"}
    assert client.post("/api/query", headers=alice).status_code == 200
    assert client.post("/api/query", headers=alice).status_code == 200
    limited = client.post("/api/query", headers=alice)
    assert limited.status_code == 429
    assert "retry-after" in limited.headers

    bob = {"Authorization": f"Bearer {sm.issue_token('bob', SECRET)}"}
    assert client.post("/api/query", headers=bob).status_code == 200


def test_issue_and_verify_token_roundtrip_and_tamper():
    token = sm.issue_token("alice", SECRET, ttl_minutes=5)
    payload = sm.verify_token(token, SECRET)
    assert payload is not None and payload["sub"] == "alice"
    assert sm.verify_token(token + "x", SECRET) is None
    assert sm.verify_token(token, "other-secret") is None
