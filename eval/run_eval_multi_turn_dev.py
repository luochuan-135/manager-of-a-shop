"""T07 多轮 dev 评测 runner（独立于 C5 dev60 / holdout30）。

特点：
- 数据集：eval/dataset/nl2sql_mt_dev.jsonl（MT_D*，≥15 题；覆盖 same_month / change_dimension /
  change_filter_value / keep_caliber 四类 followup），不读取、不修改 C5 holdout；
- 执行：通过 ChatService + session_graph(InMemorySaver + thread_id) 走真实服务端多轮状态，
  不再把历史拼进 query 文本；
- 指标：逐轮 behavior、strict EA、上下文 token（history_tokens / history_chars / messages_in /
  schema_tokens）与 LLM token 用量、延迟；输出 JSON + MD 到 eval/reports。

用法（项目根目录）：
    .venv\\Scripts\\python.exe eval\\run_eval_multi_turn_dev.py --tag mt_dev
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import traceback
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from elasticsearch import AsyncElasticsearch  # noqa: E402

from app.agent.graph import session_graph  # noqa: E402
from app.agent.history import build_turn_input, render_history_block  # noqa: E402
from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.config.app_config import app_config  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402
from app.repositories.mysql.meta_mysql_repository import MetaMySQLRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402
from app.service.chat_service import ChatService  # noqa: E402

from eval.c_schema import equivalent_rows  # noqa: E402
from eval.es_config import default_es_url  # noqa: E402
from eval.metrics_util import count_tokens, schema_text_of  # noqa: E402
from eval.run_eval import (  # noqa: E402
    TokenUsageCallback,
    _execute_sql,
    _fmt,
    _load_dataset,
    _mean,
    _percentile,
    _resolve_path,
    _sha256,
)

DEFAULT_DATASET = "eval/dataset/nl2sql_mt_dev.jsonl"
DEFAULT_OUT_DIR = "eval/reports"
DEFAULT_TAG = "mt_dev"
DEFAULT_ES_URL = default_es_url()
FOLLOWUP_CATEGORIES = ("same_month", "change_dimension", "change_filter_value", "keep_caliber")
C5_SPLIT_FILE = "eval/split_C5_dev_holdout.json"


def validate_cases(records: list[dict]) -> None:
    if len(records) < 15:
        raise ValueError(f"多轮 dev 集至少 15 题，当前 {len(records)}")
    ids = [str(r.get("id") or "") for r in records]
    if len(set(ids)) != len(ids):
        raise ValueError("多轮 dev 集存在重复 id")
    c5_holdout: set[str] = set()
    split_path = PROJECT_ROOT / C5_SPLIT_FILE
    if split_path.exists():
        split = json.loads(split_path.read_text(encoding="utf-8"))
        c5_holdout = set(split.get("holdout") or [])
    for case in records:
        cid = str(case.get("id") or "")
        if not cid.startswith("MT_"):
            raise ValueError(f"id 必须以 MT_ 开头（与 C5 隔离）：{cid}")
        if cid in c5_holdout:
            raise ValueError(f"不得包含 C5 holdout 题号：{cid}")
        if case.get("followup_category") not in FOLLOWUP_CATEGORIES:
            raise ValueError(f"{cid} followup_category 非法：{case.get('followup_category')}")
        turns = case.get("turns") or []
        if len(turns) < 2:
            raise ValueError(f"{cid} 至少需要 2 轮")
        for idx, turn in enumerate(turns, start=1):
            if not str(turn.get("user") or "").strip():
                raise ValueError(f"{cid}#{idx} 缺少 user")
            if turn.get("expected_behavior") not in ("answer", "default", "clarify", "no_data", "non_sql"):
                raise ValueError(f"{cid}#{idx} expected_behavior 非法")
            if turn.get("expected_behavior") in ("answer", "default"):
                if not str(turn.get("gold_sql") or "").strip() or not turn.get("gold_tables"):
                    raise ValueError(f"{cid}#{idx} answer/default 轮缺少 gold_sql/gold_tables")


async def _run_turn(chat_service: ChatService, case_id: str, thread_id: str,
                    turn_index: int, turn: dict, prev_state: dict[str, Any],
                    timeout: float) -> dict[str, Any]:
    handler = TokenUsageCallback()
    input_state = build_turn_input(turn["user"], prev_state)
    history_block = render_history_block(input_state) if input_state.get("followup_carry") else ""
    stages: list[str] = []
    result_rows: list | None = None
    graph_error: str | None = None
    started = time.perf_counter()

    async def _consume() -> None:
        nonlocal result_rows
        async for chunk in chat_service.stream_chat(turn["user"], thread_id=thread_id, callbacks=[handler]):
            if not isinstance(chunk, dict):
                continue
            if chunk.get("stage"):
                stages.append(str(chunk["stage"]))
            if "result" in chunk:
                result_rows = chunk["result"]

    try:
        await asyncio.wait_for(_consume(), timeout)
    except asyncio.TimeoutError:
        graph_error = f"TimeoutError: 单轮执行超过 {timeout}s"
    except Exception as exc:  # noqa: BLE001
        graph_error = f"{type(exc).__name__}: {exc}"
    latency_ms = round((time.perf_counter() - started) * 1000, 1)

    config = {"configurable": {"thread_id": thread_id}}
    try:
        snap = await session_graph.aget_state(config)
        state = dict(getattr(snap, "values", None) or {})
    except Exception as exc:  # noqa: BLE001
        state = {}
        graph_error = graph_error or f"StateReadError: {type(exc).__name__}"

    expected = str(turn.get("expected_behavior") or "answer")
    behavior = str(state.get("behavior") or ("error" if graph_error else "answer"))
    message = str(state.get("message") or "").strip()
    default_assumption = str(state.get("default_assumption") or "").strip()
    predicted_sql = str(state.get("sql") or "").strip()

    behavior_ok = behavior == expected and graph_error is None
    if behavior_ok and expected == "default":
        behavior_ok = bool(default_assumption)
    if behavior_ok and expected in ("clarify", "no_data", "non_sql"):
        behavior_ok = bool(message)

    gold_rows: list[dict] | None = None
    gold_exec_error: str | None = None
    predicted_rows: list[dict] | None = None
    predicted_exec_error: str | None = None
    strict_ea: bool | None = None
    if expected in ("answer", "default"):
        gold_rows, gold_exec_error = await _execute_sql(turn["gold_sql"])
        if predicted_sql:
            predicted_rows, predicted_exec_error = await _execute_sql(predicted_sql)
        if gold_rows is None:
            strict_ea = None
        elif predicted_rows is None:
            strict_ea = False
        else:
            try:
                strict_ea = bool(equivalent_rows(gold_rows, predicted_rows, False))
            except Exception:  # noqa: BLE001
                strict_ea = False

    if graph_error:
        failure_type = "graph_error"
    elif predicted_exec_error:
        failure_type = "execution_error"
    elif not behavior_ok:
        failure_type = "behavior_mismatch"
    elif strict_ea is False:
        failure_type = "ea_mismatch"
    else:
        failure_type = "success"

    tokens = handler.snapshot()
    schema_tokens = count_tokens(schema_text_of(state.get("table_infos") or []))
    return {
        "turn_index": turn_index,
        "user": turn["user"],
        "thread_id": thread_id,
        "expected_behavior": expected,
        "behavior": behavior,
        "behavior_ok": behavior_ok,
        "default_assumption": default_assumption or None,
        "message": message or None,
        "sql": predicted_sql,
        "strict_ea": strict_ea,
        "gold_row_count": len(gold_rows) if gold_rows is not None else None,
        "predicted_row_count": len(predicted_rows) if predicted_rows is not None else None,
        "gold_exec_error": gold_exec_error,
        "predicted_exec_error": predicted_exec_error,
        "graph_error": graph_error,
        "result_row_count": len(result_rows) if isinstance(result_rows, list) else None,
        "followup_carry": bool(input_state.get("followup_carry")),
        "messages_in": len(input_state.get("messages") or []),
        "history_chars": len(history_block),
        "history_tokens": count_tokens(history_block) if history_block else 0,
        "schema_tokens": schema_tokens,
        "llm_calls": int(tokens.get("llm_calls") or 0),
        "llm_input_tokens": int(tokens.get("input_tokens") or 0),
        "llm_output_tokens": int(tokens.get("output_tokens") or 0),
        "llm_total_tokens": int(tokens.get("total_tokens") or 0),
        "stage_order": stages,
        "latency_ms": latency_ms,
        "failure_type": failure_type,
    }


async def run_case(case: dict, repos: dict[str, Any], timeout: float) -> dict[str, Any]:
    case_id = str(case["id"])
    thread_id = f"mt_eval_{case_id}"
    turn_results: list[dict[str, Any]] = []
    started = time.perf_counter()
    async with (meta_client_manager.session_factory() as meta_session,
                dw_client_manager.session_factory() as dw_session):
        chat_service = ChatService(
            graph=session_graph,
            embedding_client=repos["embedding_client"],
            meta_mysql_repository=MetaMySQLRepository(meta_session),
            dw_mysql_repository=DWMySQLRepository(dw_session),
            column_qdrant_repository=repos["column_qdrant_repository"],
            value_es_repository=repos["value_es_repository"],
            metric_qdrant_repository=repos["metric_qdrant_repository"],
        )
        prev_state: dict[str, Any] = {}
        for idx, turn in enumerate(case["turns"], start=1):
            print(f"    turn {idx}/{len(case['turns'])}", flush=True)
            result = await _run_turn(chat_service, case_id, thread_id, idx, turn, prev_state, timeout)
            turn_results.append(result)
            print(
                f"      behavior={result['behavior']} expected={result['expected_behavior']} "
                f"ok={_fmt(result['behavior_ok'])} ea={_fmt(result['strict_ea'])} "
                f"ctx_tok={result['history_tokens']} llm_tok={result['llm_total_tokens']} "
                f"failure={result['failure_type']} latency={_fmt(result['latency_ms'], 1)}ms",
                flush=True,
            )
            snap = await session_graph.aget_state({"configurable": {"thread_id": thread_id}})
            prev_state = dict(getattr(snap, "values", None) or {})

    failed = [t for t in turn_results if t["failure_type"] != "success"]
    final = turn_results[-1]
    return {
        "id": case_id,
        "followup_category": case["followup_category"],
        "notes": case.get("notes"),
        "turns_total": len(turn_results),
        "turns": turn_results,
        "all_turns_behavior_ok": all(t["behavior_ok"] for t in turn_results),
        "all_turns_ea_ok": all(t["strict_ea"] is True for t in turn_results if t["strict_ea"] is not None),
        "turn1_behavior_ok": turn_results[0]["behavior_ok"],
        "final_behavior_ok": final["behavior_ok"],
        "ea_evaluated_turns": sum(1 for t in turn_results if t["strict_ea"] is not None),
        "ea_ok_turns": sum(1 for t in turn_results if t["strict_ea"] is True),
        "any_graph_error": any(t["graph_error"] for t in turn_results),
        "failure_type": (final["failure_type"] if final["failure_type"] != "success"
                         else (failed[0]["failure_type"] if failed else "success")),
        "wall_ms": round((time.perf_counter() - started) * 1000, 1),
        "tokens": {
            "llm_calls": sum(t["llm_calls"] for t in turn_results),
            "input_tokens": sum(t["llm_input_tokens"] for t in turn_results),
            "output_tokens": sum(t["llm_output_tokens"] for t in turn_results),
            "total_tokens": sum(t["llm_total_tokens"] for t in turn_results),
        },
    }


def build_summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    turns = [t for c in cases for t in c["turns"]]
    ea_turns = [t for t in turns if t["strict_ea"] is not None]
    by_cat: dict[str, Any] = {}
    for cat in FOLLOWUP_CATEGORIES:
        cat_cases = [c for c in cases if c["followup_category"] == cat]
        cat_turns = [t for c in cat_cases for t in c["turns"]]
        cat_ea = [t for t in cat_turns if t["strict_ea"] is not None]
        by_cat[cat] = {
            "cases": len(cat_cases),
            "turns": len(cat_turns),
            "behavior_ok_turns": sum(1 for t in cat_turns if t["behavior_ok"]),
            "behavior_rate": _mean([1.0 if t["behavior_ok"] else 0.0 for t in cat_turns]),
            "ea_evaluated_turns": len(cat_ea),
            "ea_ok_turns": sum(1 for t in cat_ea if t["strict_ea"] is True),
            "strict_ea": _mean([1.0 if t["strict_ea"] else 0.0 for t in cat_ea]),
            "context_tokens_mean": _mean([float(t["history_tokens"]) for t in cat_turns]),
            "context_tokens_max": max((t["history_tokens"] for t in cat_turns), default=0),
        }
    latencies = [t["latency_ms"] for t in turns if t.get("latency_ms") is not None]
    failure_turns: Counter = Counter(t["failure_type"] for t in turns)
    failure_cases: Counter = Counter(c["failure_type"] for c in cases)
    return {
        "total_cases": len(cases),
        "completed": sum(1 for c in cases if not c["any_graph_error"]),
        "turns_total": len(turns),
        "behavior_ok_turns": sum(1 for t in turns if t["behavior_ok"]),
        "behavior_rate_turns": _mean([1.0 if t["behavior_ok"] else 0.0 for t in turns]),
        "ea_evaluated_turns": len(ea_turns),
        "ea_ok_turns": sum(1 for t in ea_turns if t["strict_ea"] is True),
        "strict_ea": _mean([1.0 if t["strict_ea"] else 0.0 for t in ea_turns]),
        "all_turns_behavior_ok_cases": sum(1 for c in cases if c["all_turns_behavior_ok"]),
        "all_turns_ea_ok_cases": sum(
            1 for c in cases if c["ea_evaluated_turns"] == c["turns_total"] and c["ea_ok_turns"] == c["ea_evaluated_turns"]
        ),
        "by_followup_category": by_cat,
        "failure_type_counts_turns": dict(failure_turns),
        "failure_type_counts_cases": dict(failure_cases),
        "failure_cases": [c["id"] for c in cases if c["failure_type"] != "success"],
        "tokens": {
            "llm_calls_total": sum(c["tokens"]["llm_calls"] for c in cases),
            "input_tokens_total": sum(c["tokens"]["input_tokens"] for c in cases),
            "output_tokens_total": sum(c["tokens"]["output_tokens"] for c in cases),
            "total_tokens_total": sum(c["tokens"]["total_tokens"] for c in cases),
            "llm_total_tokens_per_turn": _mean([float(t["llm_total_tokens"]) for t in turns]),
        },
        "context_tokens": {
            "history_tokens_mean": _mean([float(t["history_tokens"]) for t in turns]),
            "history_tokens_max": max((t["history_tokens"] for t in turns), default=0),
            "history_chars_mean": _mean([float(t["history_chars"]) for t in turns]),
            "messages_in_mean": _mean([float(t["messages_in"]) for t in turns]),
            "messages_in_max": max((t["messages_in"] for t in turns), default=0),
            "schema_tokens_mean": _mean([float(t["schema_tokens"]) for t in turns]),
        },
        "latency_ms": {
            "mean": _mean(latencies),
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "max": round(max(latencies), 1) if latencies else None,
        },
    }


def _render_md(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        "# 多轮 dev 评测报告（T07）",
        "",
        f"- tag: `{report['meta']['tag']}`；dataset: `{report['meta']['dataset']['path']}` "
        f"(sha256 `{report['meta']['dataset_sha256'][:12]}…`, {report['meta']['dataset']['count']} 题)",
        f"- 执行方式：ChatService + session_graph（InMemorySaver + thread_id）真实服务端多轮状态；"
        f"holdout_run=`{report['meta']['holdout_run']}`",
        f"- 总题数 {s['total_cases']}（完成 {s['completed']}），总轮次 {s['turns_total']}；"
        f"行为符合 {s['behavior_ok_turns']}/{s['turns_total']}={_fmt(s['behavior_rate_turns'])}；"
        f"strict EA {s['ea_ok_turns']}/{s['ea_evaluated_turns']}={_fmt(s['strict_ea'])}",
        f"- 上下文 token（history block 代理口径）：mean {_fmt(s['context_tokens']['history_tokens_mean'], 1)} / "
        f"max {s['context_tokens']['history_tokens_max']}；messages_in max {s['context_tokens']['messages_in_max']}；"
        f"LLM tokens/turn {_fmt(s['tokens']['llm_total_tokens_per_turn'], 1)}",
        "",
        "## 分 followup 类别",
        "",
        "| 类别 | 题数 | 轮次 | 行为符合 | 行为率 | EA | context tokens mean/max |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for cat, v in s["by_followup_category"].items():
        lines.append(
            f"| {cat} | {v['cases']} | {v['turns']} | {v['behavior_ok_turns']}/{v['turns']} | "
            f"{_fmt(v['behavior_rate'])} | {v['ea_ok_turns']}/{v['ea_evaluated_turns']}={_fmt(v['strict_ea'])} | "
            f"{_fmt(v['context_tokens_mean'], 1)}/{v['context_tokens_max']} |"
        )
    lines += [
        "",
        "## 逐轮明细",
        "",
        "| 题号 | 轮 | 类别 | 用户问题 | 期望 | 实际 | 行为OK | strict EA | ctx_tok | llm_tok | 延迟ms | failure |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in report["cases"]:
        for t in case["turns"]:
            user = str(t["user"]).replace("|", "\\|").replace("\n", " ")[:80]
            lines.append(
                f"| {case['id']} | {t['turn_index']} | {case['followup_category']} | {user} | "
                f"{t['expected_behavior']} | {t['behavior']} | {_fmt(t['behavior_ok'])} | {_fmt(t['strict_ea'])} | "
                f"{t['history_tokens']} | {t['llm_total_tokens']} | {_fmt(t['latency_ms'], 1)} | {t['failure_type']} |"
            )
    lines += ["", "## 失败题 SQL/错误", ""]
    any_fail = False
    for case in report["cases"]:
        for t in case["turns"]:
            if t["failure_type"] == "success":
                continue
            any_fail = True
            lines.append(
                f"- `{case['id']}#{t['turn_index']}` [{t['failure_type']}] sql=`{t['sql'][:200]}` "
                f"err=`{(t['graph_error'] or t['predicted_exec_error'] or '')[:160]}`"
            )
    if not any_fail:
        lines.append("- 无")
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="T07 多轮 dev 评测 runner（stateful thread_id）")
    p.add_argument("--dataset", default=DEFAULT_DATASET)
    p.add_argument("--tag", default=DEFAULT_TAG)
    p.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    p.add_argument("--timeout", type=float, default=180.0)
    p.add_argument("--ids", default=None)
    p.add_argument("--es-url", default=DEFAULT_ES_URL)
    return p


async def run(args: argparse.Namespace) -> int:
    dataset_path = _resolve_path(args.dataset, PROJECT_ROOT)
    if not dataset_path.exists():
        print(f"[FAIL] 数据集不存在: {dataset_path}", file=sys.stderr)
        return 2
    records = _load_dataset(dataset_path)
    validate_cases(records)
    if args.ids:
        wanted = {x.strip() for x in args.ids.split(",") if x.strip()}
        records = [r for r in records if r["id"] in wanted]
        if not records:
            print("[FAIL] --ids 过滤后无题", file=sys.stderr)
            return 2

    request_id_ctx_var.set("eval_mt_dev")
    qdrant_client_manager.init()
    embedding_client_manager.init()
    meta_client_manager.init()
    dw_client_manager.init()
    es_client = AsyncElasticsearch(hosts=[args.es_url])
    repos = {
        "metric_qdrant_repository": MetricQdrantRepository(qdrant_client_manager.client),
        "column_qdrant_repository": ColumnQdrantRepository(qdrant_client_manager.client),
        "value_es_repository": ValueESRepository(es_client),
        "embedding_client": embedding_client_manager.client,
    }

    started_at = datetime.now()
    cases: list[dict[str, Any]] = []
    try:
        print(f"[MT dev] 共 {len(records)} 题 / {sum(len(r['turns']) for r in records)} 轮，"
              f"timeout={args.timeout}s，ES={args.es_url}", flush=True)
        for pos, case in enumerate(records, start=1):
            print(f"  ({pos}/{len(records)}) {case['id']} [{case['followup_category']}] {case['question']}",
                  flush=True)
            try:
                result = await run_case(case, repos, args.timeout)
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                result = {
                    "id": case["id"], "followup_category": case["followup_category"],
                    "notes": case.get("notes"), "turns_total": len(case.get("turns") or []),
                    "turns": [], "all_turns_behavior_ok": False, "all_turns_ea_ok": False,
                    "turn1_behavior_ok": False, "final_behavior_ok": False,
                    "ea_evaluated_turns": 0, "ea_ok_turns": 0, "any_graph_error": True,
                    "failure_type": "runner_error", "wall_ms": 0.0,
                    "tokens": {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
                    "runner_error": f"{type(exc).__name__}: {exc}",
                }
            cases.append(result)
            print(
                f"      case summary: all_behavior_ok={_fmt(result['all_turns_behavior_ok'])} "
                f"ea={result['ea_ok_turns']}/{result['ea_evaluated_turns']} failure={result['failure_type']} "
                f"wall={_fmt(result['wall_ms'], 1)}ms",
                flush=True,
            )
    finally:
        try:
            await es_client.close()
        except Exception:  # noqa: BLE001
            pass
        for closer in (dw_client_manager.close, meta_client_manager.close, qdrant_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass

    finished_at = datetime.now()
    dataset_sha = _sha256(dataset_path)
    summary = build_summary(cases)
    report = {
        "meta": {
            "tag": args.tag,
            "stage": "T07-mt-dev",
            "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
            "duration_s": round((finished_at - started_at).total_seconds(), 2),
            "dataset": {"path": str(dataset_path), "sha256": dataset_sha, "count": len(records)},
            "dataset_sha256": dataset_sha,
            "stateful": True,
            "checkpointer": "InMemorySaver",
            "execution_path": "ChatService.stream_chat + session_graph(thread_id)",
            "holdout_run": False,
            "c5_holdout_run": False,
            "model": app_config.llm.model_name,
            "es_url": args.es_url,
            "timeout": args.timeout,
            "notes": "独立 MT dev 集（MT_D*），与 C5 dev60/holdout30 隔离；不跑 holdout；"
                     "context_tokens 为注入历史块 cl100k_base 代理口径（非 DeepSeek 计费 token）。",
        },
        "summary": summary,
        "cases": cases,
    }
    out_dir = _resolve_path(args.out_dir, PROJECT_ROOT)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = finished_at.strftime("%Y%m%d_%H%M%S")
    json_path = out_dir / f"{args.tag}_{stamp}.json"
    md_path = out_dir / f"{args.tag}_{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md_path.write_text(_render_md(report), encoding="utf-8")
    print("=" * 72)
    print(f"多轮 dev 评测完成：{summary['total_cases']} 题 / {summary['turns_total']} 轮")
    print(f"行为符合 {summary['behavior_ok_turns']}/{summary['turns_total']} = {_fmt(summary['behavior_rate_turns'])}")
    print(f"strict EA {summary['ea_ok_turns']}/{summary['ea_evaluated_turns']} = {_fmt(summary['strict_ea'])}")
    print(f"context tokens mean={_fmt(summary['context_tokens']['history_tokens_mean'], 1)} "
          f"max={summary['context_tokens']['history_tokens_max']}")
    print(f"报告: {json_path}")
    print(f"      {md_path}")
    return 0


def main() -> int:
    args = build_parser().parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
