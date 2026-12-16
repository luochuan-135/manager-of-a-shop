"""T17: 实时依赖探测（/readyz）：超时 + 短缓存 + 失败 503。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.mysql_client import dw_client_manager, meta_client_manager
from app.config.app_config import app_config

READINESS_TIMEOUT = 2.0
READINESS_CACHE_TTL = 2.0


async def _probe_mysql(manager) -> None:
    if getattr(manager, "engine", None) is None:
        raise RuntimeError("mysql engine not initialized")
    async with AsyncSession(manager.engine) as session:
        await session.execute(text("SELECT 1"))


async def _probe_http(url: str, timeout: float) -> None:
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(url)
        response.raise_for_status()


def _default_probes(timeout: float) -> dict[str, Callable[[], Awaitable[None]]]:
    targets = {
        "elasticsearch": f"http://{app_config.es.host}:{app_config.es.port}/_cluster/health",
        "qdrant": f"http://{app_config.qdrant.host}:{app_config.qdrant.port}/collections",
        "tei": f"http://{app_config.embedding.host}:{app_config.embedding.port}/info",
    }
    probes: dict[str, Callable[[], Awaitable[None]]] = {
        "mysql_dw": lambda: _probe_mysql(dw_client_manager),
        "mysql_meta": lambda: _probe_mysql(meta_client_manager),
    }
    for name, url in targets.items():
        probes[name] = (lambda u=url: _probe_http(u, timeout))
    return probes


async def probe_dependencies(
        timeout: float = READINESS_TIMEOUT,
        probes: Mapping[str, Callable[[], Awaitable[None]]] | None = None,
) -> dict[str, str]:
    """并发探测全部依赖（单项超时），返回 {name: 'ok'|'failed'}。"""
    probe_map = dict(probes) if probes is not None else _default_probes(timeout)

    async def run_one(name: str, fn: Callable[[], Awaitable[None]]) -> tuple[str, str]:
        try:
            await asyncio.wait_for(fn(), timeout=timeout)
            return name, "ok"
        except Exception:  # noqa: BLE001
            return name, "failed"

    results = await asyncio.gather(*(run_one(name, fn) for name, fn in probe_map.items()))
    return dict(results)


async def check_readiness(
        app_state: Any,
        *,
        timeout: float = READINESS_TIMEOUT,
        cache_ttl: float = READINESS_CACHE_TTL,
        probe: Callable[[float], Awaitable[Mapping[str, str]]] | None = None,
        now: float | None = None,
) -> tuple[int, dict[str, Any]]:
    """返回 (http_status, payload)；短缓存命中直接复用上次探测结果。"""
    current = time.monotonic() if now is None else float(now)
    cache = getattr(app_state, "readiness_cache", None)
    if cache and cache_ttl > 0 and (current - float(cache.get("ts", 0.0))) < cache_ttl:
        payload = dict(cache["payload"])
        payload["cached"] = True
        return (503 if payload.get("failed") else 200), payload

    probe_fn = probe or probe_dependencies
    try:
        raw = await probe_fn(timeout)
        deps = {str(name): ("ok" if str(state) == "ok" else "failed")
                for name, state in dict(raw or {}).items()}
    except Exception:  # noqa: BLE001
        deps = {}
        payload = {
            "status": "unavailable",
            "service": "data-agent",
            "dependencies": deps,
            "failed": ["probe_error"],
            "cached": False,
        }
        if hasattr(app_state, "readiness_cache"):
            app_state.readiness_cache = {"ts": current, "payload": payload}
        else:
            try:
                app_state.readiness_cache = {"ts": current, "payload": payload}
            except Exception:  # noqa: BLE001
                pass
        return 503, payload

    failed = [name for name, state in deps.items() if state != "ok"]
    payload = {
        "status": "ok" if not failed else "unavailable",
        "service": "data-agent",
        "dependencies": deps,
        "failed": failed,
        "cached": False,
    }
    try:
        app_state.readiness_cache = {"ts": current, "payload": payload}
    except Exception:  # noqa: BLE001
        pass
    return (200 if not failed else 503), payload
