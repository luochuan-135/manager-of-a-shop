"""单 Agent 直出对照（B3，dev30-only）：全量 schema + 1 次 generate_sql，无召回/筛选/守卫/修复。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/run_direct.py --split dev30 --tag b3_direct
    .venv/Scripts/python.exe eval/run_direct.py --limit 5 --tag b3_direct_smoke

输出：
    eval/reports/direct_dev30_{YYYYmmdd_HHMMSS}.json
    eval/reports/direct_dev30_{YYYYmmdd_HHMMSS}.md
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import traceback
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_core.output_parsers import StrOutputParser  # noqa: E402
from langchain_core.prompts import PromptTemplate  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.agent.llm import llm  # noqa: E402
from app.agent.nodes.generate_sql import _clean_sql  # noqa: E402
from app.agent.schema_renderer import render_schema  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.config.app_config import app_config  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.models.mysql.column_info_mysql import ColumnInfoMySQL  # noqa: E402
from app.models.mysql.metric_info_mysql import MetricInfoMySQL  # noqa: E402
from app.models.mysql.table_info_mysql import TableInfoMySQL  # noqa: E402
from app.prompt.prompt_loader import load_prompt  # noqa: E402
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402

import eval.run_eval as runner  # noqa: E402
from eval.metrics_util import classify_failure, count_tokens, result_col_count  # noqa: E402

DEFAULT_DATASET = "eval/dataset/nl2sql_dev_50.jsonl"
DEFAULT_SPLIT_FILE = "eval/split_dev30_holdout20.json"
DEFAULT_OUT_DIR = "eval/reports"
MODE_NOTE = "单 Agent 直出、无修复：全量 schema + 1 次 generate_sql，不走向量召回、LLM 筛表/筛指标、输出列守卫与纠错"


def _as_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


async def _load_meta_infos(meta_session) -> tuple[list[dict], list[dict]]:
    """读取 meta 库全部 table/column/metric，构造成与 state 一致的 table_infos / metric_infos。"""
    tables = (await meta_session.execute(
        select(TableInfoMySQL).order_by(TableInfoMySQL.id))).scalars().all()
    columns = (await meta_session.execute(
        select(ColumnInfoMySQL).order_by(ColumnInfoMySQL.id))).scalars().all()
    metrics = (await meta_session.execute(
        select(MetricInfoMySQL).order_by(MetricInfoMySQL.id))).scalars().all()

    columns_by_table: dict[str, list[dict]] = defaultdict(list)
    for column in columns:
        columns_by_table[column.table_id].append({
            "name": column.name,
            "type": column.type,
            "role": column.role,
            "description": column.description,
            "alias": _as_list(column.alias),
            "examples": _as_list(column.examples),
        })

    table_infos = [
        {
            "name": table.name,
            "role": table.role,
            "description": table.description,
            "columns": list(columns_by_table.get(table.id, [])),
        }
        for table in tables
    ]
    metric_infos = [
        {"name": metric.name, "description": metric.description, "alias": _as_list(metric.alias)}
        for metric in metrics
    ]
    return table_infos, metric_infos


def _date_info() -> dict[str, str]:
    today = datetime.today()
    return {
        "date": today.strftime("%Y-%m-%d"),
        "weekday": today.strftime("%A"),
        "quarter": f"Q{(today.month - 1) // 3 + 1}",
    }


async def run_case(case: dict, chain, schema_text: str, metric_infos: list[dict],
                   date_info: dict, db_info: dict, timeout: float) -> dict:
    handler = runner.TokenUsageCallback()
    graph_error: str | None = None
    raw = ""

    started = time.perf_counter()
    try:
        raw = await asyncio.wait_for(
            chain.ainvoke(
                {"table_infos": schema_text, "metric_infos": metric_infos,
                 "date_info": date_info, "db_info": db_info, "query": case["question"]},
                config={"callbacks": [handler]},
            ),
            timeout,
        )
    except asyncio.TimeoutError:
        graph_error = f"TimeoutError: 单题生成超过 {timeout}s"
    except Exception as exc:  # noqa: BLE001
        graph_error = f"{type(exc).__name__}: {exc}"
    latency_ms = round((time.perf_counter() - started) * 1000, 1)

    predicted_sql = _clean_sql(raw or "")

    gold_rows: list[dict] | None = None
    gold_exec_error: str | None = None
    if case.get("gold_sql"):
        gold_rows, gold_exec_error = await runner._execute_sql(case["gold_sql"])

    predicted_rows: list[dict] | None = None
    predicted_exec_error: str | None = None
    if predicted_sql:
        predicted_rows, predicted_exec_error = await runner._execute_sql(predicted_sql)

    ea: bool | None = None
    if gold_rows is not None and predicted_rows is not None:
        ea = runner._rows_equal_multiset(gold_rows, predicted_rows)

    gold_col_count = result_col_count(gold_rows)
    predicted_col_count = result_col_count(predicted_rows)
    failure_type = classify_failure(
        ea=ea,
        graph_error=graph_error,
        validation_error=None,
        exec_error=predicted_exec_error,
        gold_col_count=gold_col_count,
        predicted_col_count=predicted_col_count,
        sql=predicted_sql,
        question=case["question"],
    )

    tokens = handler.snapshot()
    return {
        "id": case["id"],
        "category": case.get("category"),
        "question": case["question"],
        "gold_tables": case.get("gold_tables") or [],
        "completed": graph_error is None and gold_exec_error is None,
        "predicted_sql": predicted_sql,
        "schema_chars": len(schema_text),
        "schema_token": count_tokens(schema_text),
        "gold_col_count": gold_col_count,
        "predicted_col_count": predicted_col_count,
        "generate_sql_input_tokens": int((tokens.get("by_category") or {})
                                         .get("generate_sql", {}).get("input_tokens") or 0),
        "failure_type": failure_type,
        "ea": ea,
        "graph_error": graph_error,
        "predicted_exec_error": predicted_exec_error,
        "gold_exec_error": gold_exec_error,
        "gold_row_count": len(gold_rows) if gold_rows is not None else None,
        "predicted_row_count": len(predicted_rows) if predicted_rows is not None else None,
        "latency_ms": latency_ms,
        "tokens": tokens,
    }


def build_summary(cases: list[dict]) -> dict:
    total = len(cases) or 1
    completed = sum(1 for case in cases if case.get("completed"))
    ea_values = [1.0 if case.get("ea") else 0.0 for case in cases]
    latencies = [case["latency_ms"] for case in cases if case.get("latency_ms") is not None]

    category_tokens: dict[str, dict[str, float]] = {}
    for case in cases:
        for category, stats in (case["tokens"].get("by_category") or {}).items():
            bucket = category_tokens.setdefault(
                category, {"calls": 0.0, "input_tokens": 0.0, "output_tokens": 0.0, "total_tokens": 0.0})
            for key in bucket:
                bucket[key] += float(stats.get(key) or 0)
    tokens_by_category = {
        category: {
            "calls": int(stats["calls"]),
            "calls_mean": round(stats["calls"] / total, 4),
            "input_tokens": int(stats["input_tokens"]),
            "input_tokens_mean": round(stats["input_tokens"] / total, 4),
            "output_tokens": int(stats["output_tokens"]),
            "output_tokens_mean": round(stats["output_tokens"] / total, 4),
            "total_tokens": int(stats["total_tokens"]),
            "total_tokens_mean": round(stats["total_tokens"] / total, 4),
        }
        for category, stats in sorted(category_tokens.items())
    }
    generate_sql = tokens_by_category.get("generate_sql") or {}

    failure_type_counts: dict[str, int] = {}
    for case in cases:
        key = case.get("failure_type") or "unknown"
        failure_type_counts[key] = failure_type_counts.get(key, 0) + 1

    return {
        "total": len(cases),
        "completed": completed,
        "failed": len(cases) - completed,
        "ea_evaluated": len(cases),
        "ea": runner._mean(ea_values),
        "failure_type_counts": failure_type_counts,
        "gold_exec_error_count": sum(1 for case in cases if case.get("gold_exec_error")),
        "predicted_exec_error_count": sum(1 for case in cases if case.get("predicted_exec_error")),
        "latency_ms": {
            "mean": runner._mean(latencies),
            "p50": runner._percentile(latencies, 50),
            "p95": runner._percentile(latencies, 95),
            "p99": runner._percentile(latencies, 99),
            "max": round(max(latencies), 1) if latencies else None,
        },
        "tokens": {
            "input_mean": runner._mean([float(c["tokens"]["input_tokens"]) for c in cases]),
            "output_mean": runner._mean([float(c["tokens"]["output_tokens"]) for c in cases]),
            "total_mean": runner._mean([float(c["tokens"]["total_tokens"]) for c in cases]),
            "llm_calls_mean": runner._mean([float(c["tokens"]["llm_calls"]) for c in cases]),
            "input_total": sum(c["tokens"]["input_tokens"] for c in cases),
            "output_total": sum(c["tokens"]["output_tokens"] for c in cases),
            "total_total": sum(c["tokens"]["total_tokens"] for c in cases),
            "by_category": tokens_by_category,
        },
        "generate_sql": {
            "calls_mean": generate_sql.get("calls_mean"),
            "input_tokens_mean": generate_sql.get("input_tokens_mean"),
            "output_tokens_mean": generate_sql.get("output_tokens_mean"),
            "total_tokens_mean": generate_sql.get("total_tokens_mean"),
        },
        "avg_schema_token": runner._mean([float(c["schema_token"]) for c in cases]),
        "avg_schema_chars": runner._mean([float(c["schema_chars"]) for c in cases]),
    }


def _fmt_failure_counts(counts: dict[str, int]) -> str:
    return "；".join(f"{name}={count}" for name, count in sorted(counts.items())) or "-"


def render_markdown(meta: dict, summary: dict, cases: list[dict], repro: str) -> str:
    latency = summary["latency_ms"]
    tokens = summary["tokens"]
    generate_sql = summary["generate_sql"]
    lines: list[str] = []

    lines.append(f"# 单 Agent 直出对照报告（{meta['tag']}）")
    lines.append("")
    lines.append(f"- 生成时间：{meta['started_at']} ~ {meta['finished_at']}")
    lines.append(f"- 数据集：`{meta['dataset']['path']}`（sha256 `{meta['dataset']['sha256'][:16]}...`，"
                 f"本次 {meta['dataset']['selected_count']} 题）")
    lines.append(f"- 划分：**split={meta['split']}**；划分文件 `{meta['split_file']}`"
                 f"（sha256 `{meta['split_sha256'][:16]}...`）")
    lines.append(f"- 模型：{meta['model']}；数据库：{meta['db_dw']['host']}:{meta['db_dw']['port']}/{meta['db_dw']['database']}")
    lines.append(f"- Schema：mode=`{meta['schema']['mode']}`，max_examples={meta['schema']['max_examples']}，"
                 f"全量表={meta['schema']['tables']}，全量列={meta['schema']['columns']}")
    lines.append(f"- **{MODE_NOTE}**")
    lines.append("- 基线对照：同 split 的 B2 编排为 6 次 LLM 调用 / Schema Token 249.8 / Token 4493/题")
    lines.append("")
    lines.append("## 1. 汇总")
    lines.append("")
    lines.append("| 指标 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 总题数 | {summary['total']} |")
    lines.append(f"| 完成数 | {summary['completed']} |")
    lines.append(f"| 失败数 | {summary['failed']} |")
    lines.append(f"| EA（执行准确率） | {runner._fmt(summary['ea'])}（参与 {summary['ea_evaluated']} 题） |")
    lines.append(f"| failure_type 分布 | {_fmt_failure_counts(summary['failure_type_counts'])} |")
    lines.append(f"| 延迟 mean / P50 / P95 / P99 / max (ms) | {runner._fmt(latency['mean'], 1)} / "
                 f"{runner._fmt(latency['p50'], 1)} / {runner._fmt(latency['p95'], 1)} / "
                 f"{runner._fmt(latency['p99'], 1)} / {runner._fmt(latency['max'], 1)} |")
    lines.append(f"| Token 均值 in / out / total | {runner._fmt(tokens['input_mean'], 1)} / "
                 f"{runner._fmt(tokens['output_mean'], 1)} / {runner._fmt(tokens['total_mean'], 1)} |")
    lines.append(f"| Token 合计 in / out / total | {tokens['input_total']} / {tokens['output_total']} / "
                 f"{tokens['total_total']} |")
    lines.append(f"| LLM 调用/题 | {runner._fmt(tokens['llm_calls_mean'], 2)} |")
    lines.append(f"| generate_sql 调用/题 | {runner._fmt(generate_sql.get('calls_mean'), 2)} |")
    lines.append(f"| generate_sql Token 均值 in / out / total | {runner._fmt(generate_sql.get('input_tokens_mean'), 1)} / "
                 f"{runner._fmt(generate_sql.get('output_tokens_mean'), 1)} / "
                 f"{runner._fmt(generate_sql.get('total_tokens_mean'), 1)} |")
    lines.append(f"| Schema Token（全量 schema，cl100k 代理） | {runner._fmt(summary['avg_schema_token'], 1)} |")
    lines.append(f"| 预测执行错误数／gold 执行错误数 | {summary['predicted_exec_error_count']} / "
                 f"{summary['gold_exec_error_count']} |")
    lines.append("")
    lines.append("> 延迟为单次 generate_sql 调用耗时（不含 gold / predicted SQL 执行）。")
    lines.append("> EA 口径与 run_eval 一致：行多重集比较、忽略列名/列顺序、数值容差 0.01，列数不一致即不等。")
    lines.append("")

    failures = [case for case in cases if case.get("ea") is not True
                or case.get("graph_error") or case.get("gold_exec_error") or case.get("predicted_exec_error")]
    lines.append("## 2. 失败题清单")
    lines.append("")
    if not failures:
        lines.append("无失败题。")
    else:
        lines.append("| id | category | failure_type | 列数 pred/gold | 问题 | 错误 | predicted_sql |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for case in failures:
            error = "-"
            for key in ("graph_error", "gold_exec_error", "predicted_exec_error"):
                if case.get(key):
                    error = f"{key}: {case[key]}"
                    break
            if error == "-" and case.get("ea") is False:
                error = "结果与 gold 不一致（EA=0）"
            lines.append(
                f"| {case['id']} | {case.get('category')} | {case.get('failure_type')} | "
                f"{runner._fmt(case.get('predicted_col_count'))}/{runner._fmt(case.get('gold_col_count'))} | "
                f"{runner._md_cell(case['question'], 100)} | {runner._md_cell(error, 200)} | "
                f"{runner._md_cell(case.get('predicted_sql'), 400)} |")
    lines.append("")

    lines.append("## 复现命令")
    lines.append("")
    lines.append("```powershell")
    lines.append(repro)
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


async def run(args: argparse.Namespace) -> int:
    dataset_path = runner._resolve_path(args.dataset, PROJECT_ROOT)
    if not dataset_path.exists():
        print(f"[FAIL] 数据集不存在: {dataset_path}", file=sys.stderr)
        return 2
    dataset_sha256 = runner._sha256(dataset_path)

    split_file_path = runner._resolve_path(args.split_file, PROJECT_ROOT)
    if not split_file_path.exists():
        print(f"[FAIL] 划分文件不存在: {split_file_path}", file=sys.stderr)
        return 2
    split_data = json.loads(split_file_path.read_text(encoding="utf-8"))
    split_sha256 = runner._sha256(split_file_path)
    if split_data.get("dataset_sha256") and split_data["dataset_sha256"] != dataset_sha256:
        print("[FAIL] 划分文件 dataset_sha256 与当前数据集不一致", file=sys.stderr)
        return 2
    dev_ids = set(split_data.get("dev") or [])
    if not dev_ids:
        print(f"[FAIL] 划分文件缺少 dev 题号列表: {split_file_path}", file=sys.stderr)
        return 2

    records = runner._load_dataset(dataset_path)
    selected = [record for record in records if record["id"] in dev_ids]
    if args.ids:
        wanted = [item.strip() for item in args.ids.split(",") if item.strip()]
        outside = [item for item in wanted if item not in dev_ids]
        if outside:
            print(f"[FAIL] 题号不在 dev30 范围内（holdout 禁止运行）: {outside}", file=sys.stderr)
            return 2
        selected = [record for record in selected if record["id"] in set(wanted)]
    if args.limit is not None:
        selected = selected[:args.limit]
    if not selected:
        print("[FAIL] 过滤后没有可评测题目", file=sys.stderr)
        return 2

    request_id_ctx_var.set("direct")
    meta_client_manager.init()
    dw_client_manager.init()

    table_infos: list[dict] = []
    metric_infos: list[dict] = []
    db_info: dict = {}
    try:
        async with meta_client_manager.session_factory() as meta_session:
            table_infos, metric_infos = await _load_meta_infos(meta_session)
        async with dw_client_manager.session_factory() as dw_session:
            db_info = await DWMySQLRepository(dw_session).get_db_info()
    finally:
        for closer in (dw_client_manager.close, meta_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass

    schema_text = render_schema(table_infos, mode=app_config.generation.schema_render_mode,
                                max_examples=app_config.generation.max_examples)
    schema_columns = sum(len(table["columns"]) for table in table_infos)
    date_info = _date_info()

    prompt = PromptTemplate(template=load_prompt("generate_sql"),
                           input_variables=["table_infos", "metric_infos", "date_info", "db_info"])
    chain = prompt | llm | StrOutputParser()

    print(f"[direct] 全量 schema: {len(table_infos)} 表 / {schema_columns} 列，"
          f"schema_token={count_tokens(schema_text)}，metric_infos={len(metric_infos)} 条；"
          f"题目 {len(selected)} 题", file=sys.stderr)

    started_at = datetime.now()
    cases: list[dict] = []
    for position, case in enumerate(selected, start=1):
        print(f"  ({position}/{len(selected)}) {case['id']} {case['question']}", flush=True)
        result = await run_case(case, chain, schema_text, metric_infos, date_info, db_info, args.timeout)
        cases.append(result)
        print(f"      ea={runner._fmt(result['ea'])} failure={result['failure_type']} "
              f"latency={runner._fmt(result['latency_ms'], 1)}ms "
              f"tokens={result['tokens']['total_tokens']} calls={result['tokens']['llm_calls']} "
              f"gen_sql_in={result['generate_sql_input_tokens']}", flush=True)
    finished_at = datetime.now()

    summary = build_summary(cases)
    stamp = finished_at.strftime("%Y%m%d_%H%M%S")
    out_dir = runner._resolve_path(args.out_dir, PROJECT_ROOT)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"direct_dev30_{stamp}.json"
    md_path = out_dir / f"direct_dev30_{stamp}.md"

    repro_parts = [".venv/Scripts/python.exe eval/run_direct.py", f"--tag {args.tag}",
                   f"--split {args.split}"]
    if args.ids:
        repro_parts.append(f"--ids {args.ids}")
    if args.limit is not None:
        repro_parts.append(f"--limit {args.limit}")
    if args.timeout != 180.0:
        repro_parts.append(f"--timeout {args.timeout}")
    repro = " ".join(repro_parts)

    meta = {
        "tag": args.tag,
        "mode": "direct_single_agent",
        "mode_note": MODE_NOTE,
        "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round((finished_at - started_at).total_seconds(), 2),
        "split": args.split,
        "split_file": str(split_file_path),
        "split_sha256": split_sha256,
        "dataset_sha256": dataset_sha256,
        "dataset": {
            "path": str(dataset_path),
            "sha256": dataset_sha256,
            "count": len(records),
            "selected_count": len(selected),
        },
        "holdout_run": False,
        "allow_holdout": False,
        "model": app_config.llm.model_name,
        "db_dw": {"host": app_config.db_dw.host, "port": app_config.db_dw.port,
                  "database": app_config.db_dw.database},
        "schema": {
            "mode": app_config.generation.schema_render_mode,
            "max_examples": app_config.generation.max_examples,
            "tables": len(table_infos),
            "columns": schema_columns,
            "metric_infos": len(metric_infos),
        },
        "python": sys.version.split()[0],
        "versions": {
            "langgraph": runner._version_of("langgraph"),
            "langchain-core": runner._version_of("langchain-core"),
            "langchain": runner._version_of("langchain"),
        },
        "rounds": 1,
        "timeout": args.timeout,
        "limit": args.limit,
        "ids_filter": args.ids,
        "ablate": ["single_agent"],
        "repro_command": repro,
    }

    payload = {"meta": meta, "summary": summary, "cases": cases}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(meta, summary, cases, repro), encoding="utf-8")

    latency = summary["latency_ms"]
    tokens = summary["tokens"]
    generate_sql = summary["generate_sql"]
    print("=" * 68)
    print(f"单 Agent 直出 tag={args.tag}  题目 {summary['total']}"
          f"（完成 {summary['completed']} / 失败 {summary['failed']}）")
    print(f"EA {runner._fmt(summary['ea'])}  failure_type {_fmt_failure_counts(summary['failure_type_counts'])}")
    print(f"Schema Token {runner._fmt(summary['avg_schema_token'], 1)}  "
          f"Token 均值 in/out/total {runner._fmt(tokens['input_mean'], 1)}/"
          f"{runner._fmt(tokens['output_mean'], 1)}/{runner._fmt(tokens['total_mean'], 1)}  "
          f"LLM 调用/题 {runner._fmt(tokens['llm_calls_mean'], 2)}")
    print(f"generate_sql Token in/out/total 均值 {runner._fmt(generate_sql.get('input_tokens_mean'), 1)} / "
          f"{runner._fmt(generate_sql.get('output_tokens_mean'), 1)} / "
          f"{runner._fmt(generate_sql.get('total_tokens_mean'), 1)}")
    print(f"延迟 mean {runner._fmt(latency['mean'], 1)}ms  P50 {runner._fmt(latency['p50'], 1)}ms  "
          f"P95 {runner._fmt(latency['p95'], 1)}ms  P99 {runner._fmt(latency['p99'], 1)}ms  "
          f"max {runner._fmt(latency['max'], 1)}ms")
    print(f"报告: {json_path}")
    print(f"      {md_path}")
    print("=" * 68)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="单 Agent 直出对照（dev30-only，无召回/筛选/守卫/修复）")
    parser.add_argument("--dataset", default=DEFAULT_DATASET, help="数据集 JSONL 路径")
    parser.add_argument("--tag", default="b3_direct", help="报告标签")
    parser.add_argument("--split", default="dev30", choices=("dev30",),
                        help="只支持 dev30（holdout20 禁止运行）")
    parser.add_argument("--split-file", default=DEFAULT_SPLIT_FILE, help="dev/holdout 划分文件路径")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 题（调试）")
    parser.add_argument("--ids", default=None, help="只跑指定题号，逗号分隔（必须在 dev30 内）")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="报告输出目录")
    parser.add_argument("--timeout", type=float, default=180.0, help="单题生成超时秒数")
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
