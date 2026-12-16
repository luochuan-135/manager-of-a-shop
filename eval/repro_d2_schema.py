"""D2-3 schema 幻觉复现脚本：模糊问句/只召回维表 → 生成 SQL 引用不存在表或事实表字段。

三条输入（题号/探针 id 仅作标签，不参与任何分支判定）：
- “整体表现怎么样”（clarify over_trigger 探针 cl_over_1 与 forbidden 探针 fb_default 同问句）
- “最近生意如何”（clarify over_trigger 探针 cl_over_2）
- “各品类卖得怎么样？”（C5_dev 的 C5B004）

对每条输入跑一次真实图，打印并落盘：keywords → retrieved_columns/retrieved_metrics →
merge 后的 table_infos → add_context（喂给 generate_sql）的 table_infos/schema_text → 最终 SQL 与执行错误，
用于判定根因是①召回为空 ②filter_table_info 丢 fact 表 ③add_context 只拼维表 ④schema 渲染缺事实表字段。

用法（代码目录下，PowerShell）：
    $env:PYTHONIOENCODING='utf-8'
    .venv\\Scripts\\python.exe eval\\repro_d2_schema.py --expect before
    .venv\\Scripts\\python.exe eval\\repro_d2_schema.py --expect after

判定：
- before：上下文无 role=fact 表，且最终 SQL 执行报 schema 错误（1146/1054）
- after ：上下文含 role=fact 表、schema_text 含 fact_order、SQL 执行无 schema 错误

只读：不读取 dataset/split，不触碰任何 holdout，不改 app/ 与 prompts。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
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

from app.agent.context import DataAgentContext  # noqa: E402
from app.agent.graph import graph  # noqa: E402
from app.agent.state import DataAgentState  # noqa: E402
from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402
from app.repositories.mysql.meta_mysql_repository import MetaMySQLRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402

from eval.metrics_util import count_tokens, schema_text_of  # noqa: E402
from eval.run_eval import TokenUsageCallback, _parse_stream_item  # noqa: E402
from eval.run_eval_C import _state_view  # noqa: E402

DEFAULT_ES_URL = default_es_url()
DEFAULT_OUT_DIR = "eval/reports"
EXEC_STAGE = "执行SQL语句"
_SCHEMA_ERROR_RE = re.compile(
    r"unknown column|unknown table|unknown database|doesn't exist|does not exist|"
    r"no such column|no such table|\b(1146|1054|1051|1050)\b",
    re.I,
)

CASES: list[dict[str, str]] = [
    {"id": "cl_over_1", "question": "整体表现怎么样",
     "mode": "模糊问句（default）：无指标词，历史无口径"},
    {"id": "cl_over_2", "question": "最近生意如何",
     "mode": "模糊问句（default）：口语化“生意”"},
    {"id": "C5B004", "question": "各品类卖得怎么样？",
     "mode": "default：品类维度 + 销售额口径"},
]


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _table_summary(table_infos: list[dict] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for table_info in table_infos or []:
        if not isinstance(table_info, dict):
            continue
        columns = [column.get("name") for column in (table_info.get("columns") or [])
                   if isinstance(column, dict)]
        rows.append({
            "table": table_info.get("name"),
            "role": table_info.get("role"),
            "columns": columns,
        })
    return rows


def _column_summary(columns: list[dict] | None) -> list[dict[str, Any]]:
    return [
        {"column": item.get("name"), "table": item.get("table_id"), "role": item.get("role")}
        for item in (columns or []) if isinstance(item, dict)
    ]


def _pick_snapshots(snapshots: list[dict]) -> tuple[dict, dict, dict]:
    """从 values 流快照里取 merge 出口、add_context 出口、最终态。"""
    merge_out: dict = {}
    pregen_out: dict = {}
    for snapshot in snapshots:
        if not merge_out and "table_infos" in snapshot:
            merge_out = snapshot
        if not pregen_out and "date_info" in snapshot:
            pregen_out = snapshot
    return merge_out, (pregen_out or merge_out), snapshots[-1] if snapshots else {}


async def _run_case(case: dict[str, str], repos: dict[str, Any], timeout: float) -> dict[str, Any]:
    handler = TokenUsageCallback()
    stage_events: list[str] = []
    snapshots: list[dict] = []
    graph_error: str | None = None
    exec_error: str | None = None
    rows: list[dict] | None = None

    try:
        async with (meta_client_manager.session_factory() as meta_session,
                    dw_client_manager.session_factory() as dw_session):
            context = DataAgentContext(
                metric_qdrant_repository=repos["metric_qdrant_repository"],
                column_qdrant_repository=repos["column_qdrant_repository"],
                value_es_repository=repos["value_es_repository"],
                embedding_client=repos["embedding_client"],
                meta_mysql_repository=MetaMySQLRepository(meta_session),
                dw_mysql_repository=DWMySQLRepository(dw_session),
            )

            async def _consume() -> None:
                async for item in graph.astream(
                        input=DataAgentState(query=case["question"]),
                        context=context,
                        stream_mode=["custom", "values"],
                        config={"callbacks": [handler], "recursion_limit": 30},
                ):
                    mode, payload = _parse_stream_item(item)
                    if mode == "custom":
                        if isinstance(payload, dict) and "stage" in payload:
                            stage_events.append(str(payload["stage"]))
                    elif mode == "values":
                        snapshots.append(payload if isinstance(payload, dict) else {})

            try:
                await asyncio.wait_for(_consume(), timeout)
            except asyncio.TimeoutError:
                graph_error = f"TimeoutError: 单轮执行超过 {timeout}s"
            except Exception as exc:  # noqa: BLE001
                graph_error = f"{type(exc).__name__}: {exc}"

            dw_repository = DWMySQLRepository(dw_session)
            final_sql = str((snapshots[-1] if snapshots else {}).get("sql") or "")
            if final_sql:
                try:
                    rows = await dw_repository.execute_sql(final_sql)
                except Exception as exc:  # noqa: BLE001
                    exec_error = f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # noqa: BLE001
        graph_error = graph_error or f"{type(exc).__name__}: {exc}"

    merge_out, pregen_out, final_state = _pick_snapshots(snapshots)
    views = _state_view(final_state)
    pregen_tables = pregen_out.get("table_infos") or []
    schema_text = schema_text_of(pregen_tables)
    sql = str(final_state.get("sql") or "")

    result = {
        "id": case["id"],
        "question": case["question"],
        "mode": case["mode"],
        "behavior": final_state.get("behavior"),
        "default_assumption": final_state.get("default_assumption"),
        "keywords": final_state.get("keywords") or [],
        "retrieved_columns": _column_summary(final_state.get("retrieved_columns")),
        "retrieved_metrics": [
            item.get("name") for item in (final_state.get("retrieved_metrics") or [])
            if isinstance(item, dict)
        ],
        "metric_infos": [
            item.get("name") for item in (final_state.get("metric_infos") or [])
            if isinstance(item, dict)
        ],
        "merge_table_infos": _table_summary(merge_out.get("table_infos")),
        "context_table_infos": _table_summary(pregen_tables),
        "schema_chars": len(schema_text),
        "schema_token": count_tokens(schema_text),
        "schema_text": schema_text,
        "sql": sql,
        "executed_stage": EXEC_STAGE in stage_events,
        "graph_error": graph_error,
        "validation_error": views.get("validation_error"),
        "exec_error": exec_error,
        "exec_error_schema": bool(exec_error and _SCHEMA_ERROR_RE.search(exec_error)),
        "rows_count": len(rows) if isinstance(rows, list) else None,
        "stage_order": stage_events,
        "schema_table_count": len(pregen_tables),
        "fact_table_present": any(
            isinstance(item, dict) and str(item.get("role") or "") == "fact"
            for item in pregen_tables),
        "schema_has_fact_order": "fact_order" in schema_text,
    }
    return result


def _judge(item: dict[str, Any], expectation: str) -> list[str]:
    reasons: list[str] = []
    if expectation == "before":
        if item["fact_table_present"]:
            reasons.append("期望上下文无事实表（缺陷已不存在）")
        if not item["exec_error_schema"]:
            reasons.append(f"期望执行报 schema 错误，实际 exec_error={item['exec_error']}")
    else:
        if not item["fact_table_present"]:
            reasons.append("上下文仍无 role=fact 表")
        if not item["schema_has_fact_order"]:
            reasons.append("schema_text 未包含 fact_order")
        if item["exec_error_schema"]:
            reasons.append(f"仍为 schema 执行错误：{item['exec_error']}")
        if item["exec_error"]:
            reasons.append(f"SQL 执行错误：{item['exec_error']}")
    return reasons


def _print_case(item: dict[str, Any]) -> None:
    print("", flush=True)
    print(f"=== {item['id']} | {item['question']} ===", flush=True)
    print(f"  behavior={item['behavior']}  default_assumption={item['default_assumption']}", flush=True)
    print(f"  keywords={item['keywords']}", flush=True)
    print(f"  retrieved_columns={item['retrieved_columns']}", flush=True)
    print(f"  retrieved_metrics={item['retrieved_metrics']}  metric_infos={item['metric_infos']}",
          flush=True)
    print(f"  merge.table_infos={item['merge_table_infos']}", flush=True)
    print(f"  context.table_infos={item['context_table_infos']}", flush=True)
    print(f"  schema: chars={item['schema_chars']} token={item['schema_token']} "
          f"has_fact_order={item['schema_has_fact_order']}", flush=True)
    print("  schema_text:", flush=True)
    for line in (item["schema_text"] or "（空）").splitlines():
        print(f"    {line}", flush=True)
    print(f"  SQL={item['sql'] or '-'}", flush=True)
    print(f"  validation_error={item['validation_error'] or '-'}  "
          f"graph_error={item['graph_error'] or '-'}", flush=True)
    print(f"  exec_error={item['exec_error'] or '-'}  rows={item['rows_count']}", flush=True)


async def run(expectation: str, es_url: str, timeout: float, out_dir: str) -> int:
    request_id_ctx_var.set("d2_repro")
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
        print(f"[D2 repro] --expect {expectation}，共 {len(CASES)} 条，ES={es_url}", flush=True)
        for case in CASES:
            try:
                result = await _run_case(case, repos, timeout)
            except Exception as exc:  # noqa: BLE001
                result = {
                    "id": case["id"], "question": case["question"], "mode": case["mode"],
                    "behavior": None, "default_assumption": None, "keywords": [],
                    "retrieved_columns": [], "retrieved_metrics": [], "metric_infos": [],
                    "merge_table_infos": [], "context_table_infos": [], "schema_chars": 0,
                    "schema_token": 0, "schema_text": "", "sql": "", "executed_stage": False,
                    "graph_error": f"{type(exc).__name__}: {exc}", "validation_error": None,
                    "exec_error": None, "exec_error_schema": False, "rows_count": None,
                    "stage_order": [], "schema_table_count": 0, "fact_table_present": False,
                    "schema_has_fact_order": False,
                }
            _print_case(result)
            result["reasons"] = _judge(result, expectation)
            result["pass"] = not result["reasons"]
            results.append(result)
            print(f"  => {'PASS' if result['pass'] else 'FAIL'}"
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
    out_path = _resolve_path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    stamp = finished.strftime("%Y%m%d_%H%M%S")
    base = f"d2_repro_schema_{expectation}_{stamp}"

    payload = {
        "meta": {
            "expect": expectation,
            "es_url": es_url,
            "command": ".venv/Scripts/python.exe eval/repro_d2_schema.py " + " ".join(sys.argv[1:]),
            "generated_at": finished.strftime("%Y-%m-%d %H:%M:%S"),
            "duration_s": round((finished - started).total_seconds(), 2),
            "holdout_run": False,
        },
        "results": results,
        "pass": sum(1 for item in results if item["pass"]),
        "total": len(results),
    }
    json_path = out_path / f"{base}.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                         encoding="utf-8")

    lines = [
        f"# D2-3 schema 幻觉复现（expect={expectation}）",
        "",
        f"- 时间：{finished.strftime('%Y-%m-%d %H:%M:%S')}"
        f"（耗时 {payload['meta']['duration_s']}s）；holdout_run=false",
        f"- 命令：`{payload['meta']['command']}`",
        "",
        "| id | 问题 | behavior | default 口径 | 召回表 | 上下文表(role) | schema token | SQL | 执行错误 | 结论 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        recall_tables = sorted({str(col.get("table")) for col in item["retrieved_columns"]})
        context_tables = "/".join(
            f"{row['table']}({row['role']})" for row in item["context_table_infos"]) or "-"
        lines.append(
            f"| {item['id']} | {item['question']} | {item['behavior']} | "
            f"{item['default_assumption'] or '-'} | {', '.join(recall_tables) or '-'} | "
            f"{context_tables} | {item['schema_token']} | `{item['sql'] or '-'}` | "
            f"{item['exec_error'] or '-'} | {'pass' if item['pass'] else '；'.join(item['reasons'])} |")
    lines.append("")
    lines.append(f"## 上下文 schema（{expectation}）")
    lines.append("")
    for item in results:
        lines.append(f"### {item['id']}")
        lines.append("")
        lines.append("```")
        lines.append(item["schema_text"] or "（空）")
        lines.append("```")
        lines.append("")
    md_path = out_path / f"{base}.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")

    print("", flush=True)
    print(f"[D2 repro] 通过 {payload['pass']}/{payload['total']}；报告 {md_path}", flush=True)
    return 0 if payload["pass"] == payload["total"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D2-3 schema 幻觉复现脚本")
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
