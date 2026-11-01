"""知识库重建幂等验证：连续执行 N 次 build_meta_knowledge 并打印每次计数。

用法（在 data-agent 目录下）：
    $env:PYTHONIOENCODING='utf-8'; .venv\\Scripts\\python.exe eval/reset_and_build.py --runs 2

每次构建后输出一行 JSON：
    {"run": 1, "meta": {...}, "qdrant": {...}, "es": {...}}
退出码：全部成功且计数一致为 0，否则为 1。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text  # noqa: E402

from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.es_client import es_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402
from app.repositories.mysql.meta_mysql_repository import MetaMySQLRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402
from app.service.meta_knowledge_service import MetaKnowledgeService  # noqa: E402

DEFAULT_CONFIG = "conf/meta_config.yaml"


async def build_once(meta_config: Path) -> None:
    async with dw_client_manager.session_factory() as dw_session, \
            meta_client_manager.session_factory() as meta_session:
        meta_knowledge_service = MetaKnowledgeService(
            dw_mysql_repository=DWMySQLRepository(dw_session),
            meta_mysql_repository=MetaMySQLRepository(meta_session),
            embedding_client=embedding_client_manager.client,
            column_qdrant_repository=ColumnQdrantRepository(qdrant_client_manager.client),
            metric_qdrant_repository=MetricQdrantRepository(qdrant_client_manager.client),
            value_es_repository=ValueESRepository(es_client_manager.client),
        )
        await meta_knowledge_service.build_meta_knowledge(meta_config)


async def collect_counts() -> dict:
    async with meta_client_manager.session_factory() as session:
        async def count(sql: str) -> int:
            return int((await session.execute(text(sql))).scalar_one())

        meta_counts = {
            "table_info": await count("select count(*) from table_info"),
            "column_info": await count("select count(*) from column_info"),
            "metric_info": await count("select count(*) from metric_info"),
        }

    qdrant_client = qdrant_client_manager.client
    column_points = await qdrant_client.count(
        collection_name=ColumnQdrantRepository.collection_name, exact=True)
    metric_points = await qdrant_client.count(
        collection_name=MetricQdrantRepository.collection_name, exact=True)

    es_client = es_client_manager.client
    await es_client.indices.refresh(index=ValueESRepository.es_index_name,
                                    ignore_unavailable=True)
    es_response = await es_client.count(index=ValueESRepository.es_index_name)

    return {
        "meta": meta_counts,
        "qdrant": {
            ColumnQdrantRepository.collection_name: column_points.count,
            MetricQdrantRepository.collection_name: metric_points.count,
        },
        "es": {ValueESRepository.es_index_name: int(es_response["count"])},
    }


async def run(args: argparse.Namespace) -> int:
    config_path = Path(args.config)
    if not config_path.is_absolute():
        candidate = Path.cwd() / config_path
        config_path = candidate if candidate.exists() else PROJECT_ROOT / config_path
    if not config_path.exists():
        print(f"[错误] 配置文件不存在: {config_path}", file=sys.stderr)
        return 1

    dw_client_manager.init()
    meta_client_manager.init()
    embedding_client_manager.init()
    qdrant_client_manager.init()
    es_client_manager.init()
    try:
        snapshots = []
        for run_index in range(1, args.runs + 1):
            await build_once(config_path)
            counts = await collect_counts()
            snapshots.append(counts)
            print(json.dumps({"run": run_index, **counts}, ensure_ascii=False), flush=True)

        if any(snapshot != snapshots[0] for snapshot in snapshots[1:]):
            print("[失败] 多次构建计数不一致", file=sys.stderr)
            return 1
        return 0
    finally:
        await dw_client_manager.close()
        await meta_client_manager.close()
        await qdrant_client_manager.close()
        await es_client_manager.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="知识库重建幂等验证")
    parser.add_argument("--runs", type=int, default=2, help="连续构建次数")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="元数据配置文件路径")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\n[中断] 用户取消", file=sys.stderr)
        return 130
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
