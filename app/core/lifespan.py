import asyncio
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.embedding_client import embedding_client_manager
from app.clients.es_client import es_client_manager
from app.clients.mysql_client import dw_client_manager, meta_client_manager
from app.clients.qdrant_client import qdrant_client_manager
from app.config.app_config import app_config
from app.core.logging import logger

# 单项依赖探测超时（秒）
DEP_TIMEOUT = 2.0


async def _ping_mysql(name: str, manager) -> None:
    async with AsyncSession(manager.engine) as session:
        await session.execute(text("SELECT 1"))


async def _check_dependencies() -> dict[str, str]:
    """启动自检：任一依赖不可用则抛 RuntimeError，让进程退出（fail-fast）。

    返回各依赖的最终状态，供 `/readyz` 展示（不再发起新的远程调用）。
    """
    failures: list[str] = []
    states: dict[str, str] = {}

    for name, manager in (("mysql_dw", dw_client_manager), ("mysql_meta", meta_client_manager)):
        try:
            await asyncio.wait_for(_ping_mysql(name, manager), timeout=DEP_TIMEOUT)
            states[name] = "ok"
        except Exception as exc:  # noqa: BLE001 - 启动自检需要兜住所有异常
            logger.critical(
                "依赖不可用: {} ({}:{}) {}", name,
                manager.db_config.host, manager.db_config.port, type(exc).__name__,
            )
            states[name] = "failed"
            failures.append(name)

    targets = (
        ("elasticsearch", f"http://{app_config.es.host}:{app_config.es.port}/_cluster/health"),
        ("qdrant", f"http://{app_config.qdrant.host}:{app_config.qdrant.port}/collections"),
        ("tei", f"http://{app_config.embedding.host}:{app_config.embedding.port}/info"),
    )
    async with httpx.AsyncClient(timeout=DEP_TIMEOUT) as client:
        for name, url in targets:
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                states[name] = "ok"
            except Exception as exc:  # noqa: BLE001
                logger.critical("依赖不可用: {} ({}) {}", name, url, type(exc).__name__)
                states[name] = "failed"
                failures.append(name)

    if failures:
        raise RuntimeError("dependency not ready: " + ", ".join(failures))

    logger.info("startup dependency check passed (mysql_dw/mysql_meta/es/qdrant/tei)")
    return states


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动阶段
    dw_client_manager.init()
    meta_client_manager.init()
    es_client_manager.init()
    qdrant_client_manager.init()
    embedding_client_manager.init()
    app.state.dependencies = await _check_dependencies()
    yield
    # 关闭阶段
    await dw_client_manager.close()
    await meta_client_manager.close()
    await es_client_manager.close()
    await qdrant_client_manager.close()
