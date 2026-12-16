"""D02: /api/login 的按真实客户端 IP 限流测试（有界、短窗、429+Retry-After）。"""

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
             "RATE_LIMIT_PER_MINUTE", "JWT_EXPIRE_MINUTES", "REDIS_URL", "TRUST_PROXY",
             "LOGIN_RATE_LIMIT", "LOGIN_RATE_WINDOW_SECONDS", "LOGIN_RATE_MAX_CLIENTS")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENV_KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("APP_API_TOKEN", APP_TOKEN)
    monkeypatch.setenv("APP_ENV", "prod")
    yield


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(auth_router)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.post("/api/query")
    async def query():
        return {"ok": True}

    return app


def _client(monkeypatch, **extra) -> TestClient:
    for key, value in extra.items():
        monkeypatch.setenv(key, str(value))
    app = _build_app()
    assert sm.add_security_middleware(app, app_env="prod") is True
    return TestClient(app)


def test_login_10_attempts_then_429_with_retry_after_and_no_token_echo(monkeypatch):
    client = _client(monkeypatch)  # defaults: 10 attempts / 300s / 4096 clients
    for i in range(10):
        assert client.post("/api/login", json={"api_token": f"wrong-{i}"}).status_code == 401

    limited = client.post("/api/login", json={"api_token": APP_TOKEN})
    assert limited.status_code == 429
    retry = int(limited.headers["Retry-After"])
    assert 1 <= retry <= 300
    assert limited.json() == {"detail": "login rate limit exceeded"}
    assert APP_TOKEN not in limited.text and "access_token" not in limited.text

    # Other public probes are not consumed by the login limiter and remain reachable.
    assert client.get("/healthz").status_code == 200
    assert client.post("/api/query").status_code == 401


def test_successful_login_is_not_blocked_before_limit_and_attempts_count(monkeypatch):
    client = _client(monkeypatch, LOGIN_RATE_LIMIT="3")
    assert client.post("/api/login", json={"api_token": "bad"}).status_code == 401
    assert client.post("/api/login", json={"api_token": "bad"}).status_code == 401
    ok = client.post("/api/login", json={"api_token": APP_TOKEN})
    assert ok.status_code == 200 and ok.json().get("access_token")
    # 3 total attempts (including success) fill the window.
    assert client.post("/api/login", json={"api_token": APP_TOKEN}).status_code == 429


def test_spoofed_x_forwarded_for_is_ignored_when_trust_proxy_off(monkeypatch):
    client = _client(monkeypatch, LOGIN_RATE_LIMIT="2", TRUST_PROXY="0")
    for i in range(2):
        r = client.post("/api/login", json={"api_token": "bad"},
                        headers={"X-Forwarded-For": f"203.0.113.{i}"})
        assert r.status_code == 401
    # Changing XFF from an untrusted request must NOT get a fresh bucket.
    r = client.post("/api/login", json={"api_token": APP_TOKEN},
                    headers={"X-Forwarded-For": "198.51.100.99"})
    assert r.status_code == 429


def test_trusted_forwarded_for_buckets_are_per_real_client_ip(monkeypatch):
    client = _client(monkeypatch, LOGIN_RATE_LIMIT="2", TRUST_PROXY="1")
    ip1 = {"X-Forwarded-For": "203.0.113.10, 10.0.0.1"}
    for _ in range(2):
        assert client.post("/api/login", json={"api_token": "bad"}, headers=ip1).status_code == 401
    assert client.post("/api/login", json={"api_token": APP_TOKEN}, headers=ip1).status_code == 429
    # A different trusted forwarded client is still allowed its own window.
    ip2 = {"X-Forwarded-For": "203.0.113.11, 10.0.0.1"}
    assert client.post("/api/login", json={"api_token": APP_TOKEN}, headers=ip2).status_code == 200


def test_login_limiter_window_expires_and_retry_after_is_bounded(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(sm.time, "monotonic", lambda: now[0])
    limiter = sm.LoginAttemptLimiter(limit=2, window_seconds=60)
    assert limiter.allow("203.0.113.5") == (True, 0)
    now[0] = 1001.0
    assert limiter.allow("203.0.113.5") == (True, 0)
    now[0] = 1002.0
    allowed, retry = limiter.allow("203.0.113.5")
    assert allowed is False and retry == 58
    now[0] = 1060.0  # first hit exactly reaches the 60s window end; second is still in window
    assert limiter.allow("203.0.113.5") == (True, 0)


def test_login_limiter_store_is_bounded_and_evicts_lru():
    limiter = sm.LoginAttemptLimiter(limit=5, window_seconds=60, max_clients=3)
    for ip in ("203.0.113.1", "203.0.113.2", "203.0.113.3"):
        assert limiter.allow(ip)[0] is True
    assert limiter.tracked_clients == 3
    limiter.allow("203.0.113.4")
    assert limiter.tracked_clients == 3  # never exceeds max_clients
    # Oldest key was evicted (LRU): it gets a fresh window rather than remembering old hits.
    assert limiter.allow("203.0.113.1") == (True, 0)
