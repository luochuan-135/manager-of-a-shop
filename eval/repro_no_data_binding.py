"""D0-1 复现脚本：显式实体取值未绑定 → 全量聚合被当成功。

三类失败模式各一条（品牌不存在 / 大区不存在 / 商品不存在），取值取自
`eval/probes/D0_no_data_probes.jsonl` 已有取值（OPPO / 西北 / Mate 70），
不针对任何具体题号或 holdout 已暴露取值。

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\repro_no_data_binding.py --expect before
    .venv\\Scripts\\python.exe eval\\repro_no_data_binding.py --expect after

判定：
- before：behavior=answer、已执行 SQL、SQL 不含该取值、结果行数等于全量聚合行数
- after ：behavior=no_data、未执行 SQL（sql 为空）

实现直接复用 `eval/run_eval_C5.py` 的 `_run_turn`（其内部为 `_run_graph_turn`），
与 C5 评测完全同一装配方式；不读取 dataset/split，不触碰任何 holdout。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from eval.es_config import default_es_url  # noqa: E402

from elasticsearch import AsyncElasticsearch  # noqa: E402

from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402

from eval.run_eval import _execute_sql  # noqa: E402
from eval.run_eval_C5 import _run_turn  # noqa: E402

DEFAULT_ES_URL = default_es_url()
DEFAULT_OUT_DIR = "eval/reports"
EXEC_STAGE = "执行SQL语句"

# 全量聚合对照 SQL：去掉实体过滤后的同一聚合（只用于核对“结果=全量聚合”）
CASES: list[dict[str, Any]] = [
    {
        "id": "repro_brand_not_exist",
        "mode": "品牌不存在",
        "question": "OPPO 手机 2025 年 1 月的销售额是多少",
        "value": "OPPO",
        "control_sql": (
            "SELECT ROUND(SUM(f.order_amount), 2) AS 销售额 FROM fact_order f "
            "WHERE f.date_id BETWEEN 20250101 AND 20250131"
        ),
    },
    {
        "id": "repro_region_not_exist",
        "mode": "大区不存在",
        "question": "西北大区 2025 年 1 月的销售额",
        "value": "西北",
        "control_sql": (
            "SELECT ROUND(SUM(f.order_amount), 2) AS 销售额 FROM fact_order f "
            "WHERE f.date_id BETWEEN 20250101 AND 20250131"
        ),
    },
    {
        "id": "repro_product_not_exist",
        "mode": "商品不存在",
        "question": "华为 Mate 70 的销量",
        "value": "Mate 70",
        "control_sql": "SELECT SUM(f.order_quantity) AS 销量 FROM fact_order f",
    },
]


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _first_row_value(rows: list[dict] | None) -> str:
    if not rows:
        return "-"
    first = rows[0]
    return " ".join(f"{key}={value}" for key, value in first.items())


async def _run_case(case: dict[str, Any], repos: dict[str, Any], timeout: float) -> dict[str, Any]:
    turn = {
        "user": case["question"],
        "expected_behavior": "answer",
        "gold_sql": None,
        "gold_tables": [],
        "result_snapshot": [],
        "clarification_hint": None,
        "no_data_reason": None,
        "default_assumption": None,
    }
    eval_case = {
        "id": case["id"],
        "case_type": "repro",
        "question": case["question"],
        "turns": None,
        "date_format_equivalence": False,
        "gold_tables": [],
    }
    print(f"  [{case['mode']}] {case['question']}", flush=True)
    result = await _run_turn(eval_case, turn, 1, case["question"], repos, timeout)

    sql = str(result.get("sql") or "")
    executed = bool(result.get("executed_sql"))
    rows = result.get("predicted_rows")
    row_count = len(rows) if isinstance(rows, list) else None
    contains = case["value"].lower() in sql.lower()

    control_rows, control_error = await _execute_sql(case["control_sql"])
    control_count = len(control_rows) if isinstance(control_rows, list) else None

    print(
        f"    behavior={result.get('behavior')} executed_sql={executed} "
        f"sql_contains_value={contains} row_count={row_count} "
        f"control_row_count={control_count} graph_error={result.get('graph_error') or '-'}",
        flush=True,
    )
    print(f"    executed_sql_text={sql or '-'}", flush=True)
    print(f"    result_row={_first_row_value(rows)}", flush=True)
    print(f"    control_row={_first_row_value(control_rows)}"
          f"{f'（对照执行错误：{control_error}）' if control_error else ''}", flush=True)

    return {
        "id": case["id"],
        "mode": case["mode"],
        "question": case["question"],
        "value": case["value"],
        "behavior": result.get("behavior"),
        "executed_sql": executed,
        "sql": sql,
        "sql_contains_value": contains,
        "row_count": row_count,
        "control_row_count": control_count,
        "equal_full_aggregation": row_count is not None and row_count == control_count,
        "control_sql": case["control_sql"],
        "graph_error": result.get("graph_error"),
        "stage_order": result.get("stage_order") or [],
        "result_row": _first_row_value(rows),
        "control_row": _first_row_value(control_rows),
        "control_error": control_error,
    }


def _judge(case: dict[str, Any], expectation: str) -> list[str]:
    reasons: list[str] = []
    if expectation == "before":
        if case["behavior"] != "answer":
            reasons.append(f"behavior 期望 answer 实际 {case['behavior']}")
        if not case["executed_sql"]:
            reasons.append("期望执行 SQL，实际未执行")
        if case["sql_contains_value"]:
            reasons.append("期望 SQL 不含取值，实际已绑定（缺陷未复现）")
        if not case["equal_full_aggregation"]:
            reasons.append(
                f"期望结果行数等于全量聚合行数，实际 row_count={case['row_count']} "
                f"control={case['control_row_count']}")
    elif expectation == "after":
        if case["behavior"] != "no_data":
            reasons.append(f"behavior 期望 no_data 实际 {case['behavior']}")
        if case["executed_sql"]:
            reasons.append("期望不执行 SQL，实际执行（违规执行）")
        if case["sql"]:
            reasons.append("期望 sql 为空，实际非空")
    return reasons


async def run(expectation: str, es_url: str, timeout: float, out_dir: str) -> int:
    request_id_ctx_var.set("d0_repro")
    qdrant_client_manager.init()
    embedding_client_manager.init()
    meta_client_manager.init()
    dw_client_manager.init()
    es_client = AsyncElasticsearch(hosts=[es_url])
    repos = {
        "metric_qdrant_repository": MetricQdrantRepository(qdrant_client_manager.client),
        "column_qdrant_repository": ColumnQdrantRepository(qdrant_client_manager.client),
        "value_es_repository": ValueESRepository(es_client),
        "embedding_client": embedding_client_manager.client,
    }

    started = datetime.now()
    results: list[dict[str, Any]] = []
    try:
        print(f"[D0 repro] --expect {expectation}，共 {len(CASES)} 条，ES={es_url}", flush=True)
        for case in CASES:
            try:
                result = await _run_case(case, repos, timeout)
            except Exception as exc:  # noqa: BLE001
                result = {
                    "id": case["id"], "mode": case["mode"], "question": case["question"],
                    "value": case["value"], "behavior": None, "executed_sql": False, "sql": "",
                    "sql_contains_value": False, "row_count": None, "control_row_count": None,
                    "equal_full_aggregation": False, "control_sql": case["control_sql"],
                    "graph_error": f"{type(exc).__name__}: {exc}", "stage_order": [],
                    "result_row": "-", "control_row": "-", "control_error": None,
                }
            result["reasons"] = _judge(result, expectation)
            result["pass"] = not result["reasons"]
            results.append(result)
            print(f"    => {'PASS' if result['pass'] else 'FAIL'}"
                  + (f" reasons={result['reasons']}" if result["reasons"] else ""), flush=True)
    finally:
        try:
            await es_client.close()
        except Exception:  # noqa: BLE001
            pass
        for closer in (dw_client_manager.close, meta_client_manager.close,
                       qdrant_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass

    finished = datetime.now()
    lines = [
        f"# D0-1 no_data 值绑定复现（expect={expectation}）",
        "",
        f"- 时间：{finished.strftime('%Y-%m-%d %H:%M:%S')}（耗时 "
        f"{round((finished - started).total_seconds(), 2)}s）",
        f"- 命令：`{' '.join(sys.argv)}`",
        "",
        "| id | 模式 | 取值 | behavior | executed_sql | SQL 含取值 | 结果行数 | 全量聚合行数 | 结论 | 说明 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        lines.append(
            f"| {item['id']} | {item['mode']} | {item['value']} | {item['behavior']} | "
            f"{'Y' if item['executed_sql'] else 'N'} | {'Y' if item['sql_contains_value'] else 'N'} | "
            f"{item['row_count']} | {item['control_row_count']} | "
            f"{'pass' if item['pass'] else 'fail'} | {'；'.join(item['reasons']) or '-'} |"
        )
    lines.append("")
    lines.append("## 执行 SQL")
    lines.append("")
    for item in results:
        lines.append(f"- `{item['id']}`：`{(item['sql'] or '-')}`")
    lines.append("")

    out_path = _resolve_path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    stamp = finished.strftime("%Y%m%d_%H%M%S")
    md_path = out_path / f"repro_no_data_binding_{expectation}_{stamp}.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print("", flush=True)
    passed = sum(1 for item in results if item["pass"])
    print(f"[D0 repro] 通过 {passed}/{len(results)}；报告 {md_path}", flush=True)
    return 0 if passed == len(results) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D0-1 no_data 值绑定复现脚本")
    parser.add_argument("--expect", choices=("before", "after"), default="before")
    parser.add_argument("--es-url", default=DEFAULT_ES_URL)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return asyncio.run(run(args.expect, args.es_url, args.timeout, args.out_dir))


if __name__ == "__main__":
    raise SystemExit(main())
