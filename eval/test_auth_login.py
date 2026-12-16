"""A08-005 / A08-003 login + auth tests: /api/login, default-on auth, token flow."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api.routers.auth_router import auth_router  # noqa: E402
from app.core import security_middleware as sm  # noqa: E402

SECRET = "unit-jwt-secret-32-chars-abcdefghij"
APP_TOKEN = "unit-app-api-token-xyz"
_ENV_KEYS = ("SECURITY_ENABLED", "JWT_SECRET", "APP_ENV", "APP_API_TOKEN",
             "RATE_LIMIT_PER_MINUTE", "JWT_EXPIRE_MINUTES", "REDIS_URL", "TRUST_PROXY")


@pytest.fixture(autouse=True)
def _clean_auth_env(monkeypatch):
    for name in _ENV_KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "prod")
    yield


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(auth_router)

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

    return app


def _login_client(monkeypatch, *, secret=SECRET, app_token=APP_TOKEN, ttl="5"):
    monkeypatch.setenv("JWT_SECRET", secret)
    monkeypatch.setenv("APP_API_TOKEN", app_token)
    monkeypatch.setenv("JWT_EXPIRE_MINUTES", ttl)
    app = _build_app()
    assert sm.add_security_middleware(app, app_env="prod") is True
    return TestClient(app)


def test_login_success_returns_short_lived_jwt_and_authorizes(monkeypatch):
    client = _login_client(monkeypatch)
    # Protected paths reject anonymous before login.
    assert client.post("/api/query").status_code == 401
    assert client.get("/docs").status_code == 401
    assert client.get("/openapi.json").status_code == 401
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200

    bad = client.post("/api/login", json={"api_token": "wrong-token"})
    assert bad.status_code == 401
    assert client.post("/api/login", json={}).status_code == 401

    good = client.post("/api/login", json={"api_token": APP_TOKEN})
    assert good.status_code == 200
    data = good.json()
    assert data["token_type"] == "bearer"
    assert data["expires_in"] == 300
    assert "JWT_SECRET" not in str(data)
    payload = sm.verify_token(data["access_token"], SECRET)
    assert payload is not None and payload["sub"] == "api-token"
    assert payload["exp"] - payload["iat"] == 300

    headers = {"Authorization": "Bearer " + data["access_token"]}
    assert client.post("/api/query", headers=headers).status_code == 200
    assert client.get("/docs", headers=headers).status_code == 200
    assert client.get("/openapi.json", headers=headers).status_code == 200


def test_login_accepts_token_field_alias(monkeypatch):
    client = _login_client(monkeypatch)
    resp = client.post("/api/login", json={"token": APP_TOKEN})
    assert resp.status_code == 200
    assert resp.json()["access_token"]


def test_login_wrong_or_absent_token_401(monkeypatch):
    client = _login_client(monkeypatch)
    for body in ({"api_token": ""}, {"api_token": "x"}, {"token": "x"}, {}):
        assert client.post("/api/login", json=body).status_code == 401


def test_login_not_configured_returns_503(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)
    app = _build_app()
    sm.add_security_middleware(app, app_env="prod")
    client = TestClient(app)
    assert client.post("/api/login", json={"api_token": "x"}).status_code == 503
    # Public probes stay public.
    assert client.get("/healthz").status_code == 200


def test_wrong_token_cannot_access_docs_or_query(monkeypatch):
    client = _login_client(monkeypatch)
    headers = {"Authorization": "Bearer not-a-real-token"}
    assert client.post("/api/query", headers=headers).status_code == 401
    assert client.get("/docs", headers=headers).status_code == 401
    assert client.get("/openapi.json", headers=headers).status_code == 401
    # expired / signed by wrong secret also rejected
    token = sm.issue_token("api-token", SECRET, ttl_minutes=-1)
    assert client.post("/api/query", headers={"Authorization": "Bearer " + token}).status_code == 401
    badsig = sm.issue_token("api-token", "other-secret", ttl_minutes=5)
    assert client.get("/docs", headers={"Authorization": "Bearer " + badsig}).status_code == 401
