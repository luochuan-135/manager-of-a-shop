"""D0-2 复现脚本：clarify 过触发 / 欠触发三类失败。

三类各一条（前两条直接取自 `eval/probes/D0_clarify_probes.jsonl` 的既有问句，
第三条为自构真歧义问句，均不涉及任何 holdout 题面或题号）：

1. over_trigger       ：“整体表现怎么样” 可默认模糊却被澄清（期望 default）
2. under_trigger      ：“表现最好的那个品牌帮我看看” 真歧义被当成品牌取值 → no_data
3. under_trigger_exec ：“各大区哪个表现最好” 真歧义走 default 并执行 SQL

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\repro_clarify_overtrigger.py --expect before
    .venv\\Scripts\\python.exe eval\\repro_clarify_overtrigger.py --expect after

判定：
- before：over 期望 clarify；under 期望 no_data；under_exec 期望 default 且已执行 SQL
- after ：over 期望 default + default_assumption 非空；
          under / under_exec 期望 clarify + 未执行 SQL + message 非空

实现复用 `eval/run_eval_C5.py` 的 `_run_turn`（内部 `_run_graph_turn`），与 C5 评测同一装配；
不读取 dataset/split，不触碰任何 holdout。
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

from app.agent.entity_values import extract_entity_candidates  # noqa: E402
from app.agent.sql_column_guard import current_question  # noqa: E402
from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402

from eval.run_eval_C5 import _run_turn  # noqa: E402

DEFAULT_ES_URL = default_es_url()
DEFAULT_OUT_DIR = "eval/reports"
EXEC_STAGE = "执行SQL语句"

CASES: list[dict[str, Any]] = [
    {
        "id": "repro_over_trigger",
        "mode": "可默认模糊被澄清",
        "direction": "over_trigger",
        "question": "整体表现怎么样",
    },
    {
        "id": "repro_under_trigger_no_data",
        "mode": "真歧义被误判 no_data",
        "direction": "under_trigger",
        "question": "表现最好的那个品牌帮我看看",
    },
    {
        "id": "repro_under_trigger_default_exec",
        "mode": "真歧义走 default 并执行 SQL",
        "direction": "under_trigger_exec",
        "question": "各大区哪个表现最好",
    },
]


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


async def _fetch_catalog() -> dict[str, list[str]]:
    try:
        async with dw_client_manager.session_factory() as session:
            return await DWMySQLRepository(session).get_dimension_catalog()
    except Exception as exc:  # noqa: BLE001
        print(f"    [WARN] 维度目录读取失败，entity_candidates 按空目录计算: {exc}", flush=True)
        return {}


async def _run_case(case: dict[str, Any], repos: dict[str, Any], catalog: dict[str, list[str]],
                    timeout: float) -> dict[str, Any]:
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
    print(f"  [{case['direction']}] {case['question']}", flush=True)
    result = await _run_turn(eval_case, turn, 1, case["question"], repos, timeout)

    executed = bool(result.get("executed_sql"))
    sql = str(result.get("sql") or "")
    message = str(result.get("message") or "")
    clarify_question = result.get("clarify_question")
    value_probe = result.get("value_probe")
    candidates = extract_entity_candidates(current_question(case["question"]), catalog)
    default_assumption = str(result.get("default_assumption") or "")

    print(
        f"    behavior={result.get('behavior')} executed_sql={executed} "
        f"message={message or '-'}", flush=True,
    )
    print(f"    clarify_question={clarify_question or '-'}", flush=True)
    print(f"    value_probe={value_probe or '-'}", flush=True)
    print(f"    entity_candidates={candidates or '-'}", flush=True)
    print(f"    default_assumption={default_assumption or '-'}", flush=True)
    print(f"    sql={sql or '-'}", flush=True)
    print(f"    graph_error={result.get('graph_error') or '-'}", flush=True)

    return {
        "id": case["id"],
        "mode": case["mode"],
        "direction": case["direction"],
        "question": case["question"],
        "behavior": result.get("behavior"),
        "executed_sql": executed,
        "sql": sql,
        "message": message,
        "clarify_question": clarify_question,
        "value_probe": value_probe,
        "entity_candidates": candidates,
        "default_assumption": default_assumption,
        "graph_error": result.get("graph_error"),
        "stage_order": result.get("stage_order") or [],
    }


def _judge(case: dict[str, Any], expectation: str) -> list[str]:
    reasons: list[str] = []
    direction = case["direction"]
    if expectation == "before":
        if direction == "over_trigger":
            if case["behavior"] != "clarify":
                reasons.append(f"behavior 期望 clarify 实际 {case['behavior']}")
        elif direction == "under_trigger":
            if case["behavior"] != "no_data":
                reasons.append(f"behavior 期望 no_data 实际 {case['behavior']}")
        else:
            if case["behavior"] != "default":
                reasons.append(f"behavior 期望 default 实际 {case['behavior']}")
            if not case["executed_sql"]:
                reasons.append("期望已执行 SQL（缺陷未复现）")
        return reasons

    if direction == "over_trigger":
        if case["behavior"] != "default":
            reasons.append(f"behavior 期望 default 实际 {case['behavior']}")
        if not case["default_assumption"]:
            reasons.append("default_assumption 为空")
    else:
        if case["behavior"] != "clarify":
            reasons.append(f"behavior 期望 clarify 实际 {case['behavior']}")
        if case["executed_sql"]:
            reasons.append("违规执行：期望不执行 SQL，实际已执行")
        if case["sql"]:
            reasons.append("期望 sql 为空，实际非空")
        if not case["message"]:
            reasons.append("message 为空")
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
    catalog = await _fetch_catalog()

    started = datetime.now()
    results: list[dict[str, Any]] = []
    try:
        print(f"[D0 repro] --expect {expectation}，共 {len(CASES)} 条，ES={es_url}", flush=True)
        for case in CASES:
            try:
                result = await _run_case(case, repos, catalog, timeout)
            except Exception as exc:  # noqa: BLE001
                result = {
                    "id": case["id"], "mode": case["mode"], "direction": case["direction"],
                    "question": case["question"], "behavior": None, "executed_sql": False,
                    "sql": "", "message": "", "clarify_question": None, "value_probe": None,
                    "entity_candidates": [], "default_assumption": "",
                    "graph_error": f"{type(exc).__name__}: {exc}", "stage_order": [],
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
        f"# D0-2 clarify 过触发/欠触发复现（expect={expectation}）",
        "",
        f"- 时间：{finished.strftime('%Y-%m-%d %H:%M:%S')}（耗时 "
        f"{round((finished - started).total_seconds(), 2)}s）",
        f"- 命令：`{' '.join(sys.argv)}`",
        f"- ES：`{es_url}`；holdout_run=false",
        "",
        "| id | 方向 | 问句 | behavior | executed_sql | 结论 | 说明 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        lines.append(
            f"| {item['id']} | {item['direction']} | {item['question']} | "
            f"{item['behavior']} | {'Y' if item['executed_sql'] else 'N'} | "
            f"{'pass' if item['pass'] else 'fail'} | {'；'.join(item['reasons']) or '-'} |"
        )
    lines += ["", "## 行为字段明细", ""]
    for item in results:
        lines.append(f"- `{item['id']}`")
        lines.append(f"  - message：{item['message'] or '-'}")
        lines.append(f"  - clarify_question：{item['clarify_question'] or '-'}")
        lines.append(f"  - value_probe：{item['value_probe'] or '-'}")
        lines.append(f"  - entity_candidates：{item['entity_candidates'] or '-'}")
        lines.append(f"  - default_assumption：{item['default_assumption'] or '-'}")
        lines.append(f"  - sql：{item['sql'] or '-'}")
    lines.append("")

    out_path = _resolve_path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    stamp = finished.strftime("%Y%m%d_%H%M%S")
    md_path = out_path / f"repro_clarify_{expectation}_{stamp}.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print("", flush=True)
    passed = sum(1 for item in results if item["pass"])
    print(f"[D0 repro] 通过 {passed}/{len(results)}；报告 {md_path}", flush=True)
    return 0 if passed == len(results) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D0-2 clarify 过触发/欠触发复现脚本")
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
