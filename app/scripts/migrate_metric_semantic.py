"""T11 幂等迁移：为 meta.metric_info 补齐指标语义字段并修正 aggregation 长度。

注意：需要 meta 库写权限，运行前用管理员账号覆盖环境变量（与 build_meta_knowledge 相同）：
    $env:DB_USER='atguigu'; $env:DB_PASSWORD='<admin>'

用法（项目根目录）：
    .venv\\Scripts\\python.exe -m app.scripts.migrate_metric_semantic
"""
from __future__ import annotations

import asyncio

from app.clients.mysql_client import meta_client_manager
from app.core.logging import logger
from app.repositories.mysql.meta_mysql_repository import (
    METRIC_SEMANTIC_COLUMNS,
    MetaMySQLRepository,
)


async def migrate() -> list[str]:
    meta_client_manager.init()
    try:
        async with meta_client_manager.session_factory() as session:
            added = await MetaMySQLRepository(session).ensure_metric_semantic_columns()
        return added
    finally:
        await meta_client_manager.close()


def main() -> int:
    added = asyncio.run(migrate())
    logger.info(f"metric_info 语义列迁移完成，本次新增: {added or '无（已是最新）'}")
    print(f"added_columns={added}")
    print(f"required_columns={[name for name, _ in METRIC_SEMANTIC_COLUMNS]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
