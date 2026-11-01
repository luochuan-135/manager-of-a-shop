"""D2-2 可观测性三层指标聚合报告（只读报告，不重新执行评测）。

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\d2_metrics_report.py `
        --report eval/reports/d2_obs_dev_<ts>.json `
        --probes eval/reports/d0_probes_d2_obs_probes_<ts>.json

输出：
    eval/reports/d2_metrics_<ts>.json
    eval/reports/d2_metrics_<ts>.md

三层口径：
- 基础设施层：端到端延迟分位数、分阶段/DB 执行耗时、错误率、吞吐（离线单次基准）；
- LLM 层：in/out/total token、每题 token、每会话成本（未配置单价时只给 token 与相对成本）、
  TTFT（用 `stage_ms["生成SQL"]` 作 proxy）、Provider 错误率（用 graph_error 文本作 proxy）；
- Agent 行为层：阶段数直方图、工具调用成功率、会话结束原因、任务成功率、
  forbidden_execution / output_guard_blocked / answer_empty_sql 计数。

本脚本不修改 `run_eval_C5.py`、`run_probes_D0.py`、数据集/split、prompts、conf。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

EXEC_STAGE = "执行SQL语句"
GENERATE_STAGE = "生成SQL"
ANSWER_LIKE = ("answer", "default", "regression")
_PROVIDER_ERROR_RE = None


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _percentile(values: list[float], p: float) -> float | None:
    """nearest-rank 分位数（与人工读报告口径一致，便于跨版本比较）。"""
    if not values:
        return None
    data = sorted(float(v) for v in values)
    if len(data) == 1:
        return round(data[0], 1)
    rank = max(0, min(len(data) - 1, int(math.ceil(p / 100.0 * len(data))) - 1))
    return round(data[rank], 1)


def _dist(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "mean": None, "p50": None, "p95": None, "p99": None, "max": None}
    data = [float(v) for v in values]
    return {
        "count": len(data),
        "mean": round(sum(data) / len(data), 1),
        "p50": _percentile(data, 50),
        "p95": _percentile(data, 95),
        "p99": _percentile(data, 99),
        "max": round(max(data), 1),
    }


def _ratio(numerator: float, denominator: float) -> float | None:
    if not denominator:
        return None
    return round(float(numerator) / float(denominator), 4)


def _turns_of(case: dict[str, Any]) -> list[dict[str, Any]]:
    turns = case.get("turns")
    if turns:
        return list(turns)
    return [{
        "turn_index": 1,
        "expected_behavior": case.get("expected_behavior"),
        "behavior": case.get("final_behavior"),
        "sql": case.get("final_predicted_sql"),
        "executed_sql": case.get("executed_sql"),
        "stage_order": [],
        "latency_ms": case.get("latency_ms"),
        "stage_ms": {},
        "graph_error": case.get("final_graph_error"),
        "validation_error": case.get("final_validation_error"),
        "predicted_exec_error": case.get("final_predicted_exec_error"),
        "intercept_reason": case.get("intercept_reason"),
    }]


def _all_turns(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [turn for case in cases for turn in _turns_of(case)]


def _turn_latency(turn: dict[str, Any], case: dict[str, Any]) -> float | None:
    value = turn.get("latency_ms")
    if value is None and len(_turns_of(case)) == 1:
        value = case.get("latency_ms")
    return float(value) if value is not None else None


def _provider_error_proxy(turns: list[dict[str, Any]]) -> tuple[int, list[str]]:
    """Provider 错误率 proxy：graph_error 文本命中 provider/timeout/429/5xx 的轮次。"""
    import re
    global _PROVIDER_ERROR_RE
    if _PROVIDER_ERROR_RE is None:
        _PROVIDER_ERROR_RE = re.compile(
            r"openai|langchain|deepseek|anthropic|dashscope|llm|rate limit|429|"
            r"\b5\d\d\b|server error|connection|timeout|timed out", re.I)
    matched: list[str] = []
    for turn in turns:
        text = str(turn.get("graph_error") or "")
        if text and _PROVIDER_ERROR_RE.search(text):
            matched.append(f"{turn.get('case_id', '-')}#{turn.get('turn_index')}")
    return len(matched), matched


# ---------------------------------------------------------------------------
# 三层聚合
# ---------------------------------------------------------------------------
def _infra_layer(report: dict[str, Any], cases: list[dict[str, Any]], turns: list[dict[str, Any]]) -> dict:
    meta = report.get("meta") or {}
    summary = report.get("summary") or {}

    latencies = []
    for case in cases:
        for turn in _turns_of(case):
            value = _turn_latency(turn, case)
            if value is not None:
                latencies.append(value)
    stage_values: dict[str, list[float]] = {}
    for turn in turns:
        for stage, value in (turn.get("stage_ms") or {}).items():
            if isinstance(value, (int, float)):
                stage_values.setdefault(str(stage), []).append(float(value))
    stage_stats = {stage: _dist(values) for stage, values in stage_values.items()}

    db_exec_ms = _dist(stage_values.get(EXEC_STAGE, []))
    duration_s = float(meta.get("duration_s") or 0.0) or None
    total_cases = len(cases)
    total_turns = len(turns)
    throughput = {
        "duration_s": duration_s,
        "cases": total_cases,
        "turns": total_turns,
        "queries_per_s": _ratio(total_cases, duration_s),
        "turns_per_s": _ratio(total_turns, duration_s),
        "note": "离线单次基准（评测进程串行执行，不是生产流量吞吐）",
    }

    errors = summary.get("errors") or {}
    graph_turns = int(errors.get("graph_error_turns") or 0)
    validation_turns = int(errors.get("validation_error_turns") or 0)
    exec_turns = int(errors.get("predicted_exec_error_turns") or 0)
    unique_exec = int(errors.get("exec_error_unique_turns") or 0)
    return {
        "latency_ms": _dist(latencies),
        "latency_source": "cases[].turns[].latency_ms（缺省时单轮题回退 cases[].latency_ms）",
        "stage_ms": stage_stats,
        "stage_source": "cases[].turns[].stage_ms（由 custom stream 的 stage 事件相邻差值计算）",
        "db_exec_ms": db_exec_ms,
        "db_exec_source": f"cases[].turns[].stage_ms[\"{EXEC_STAGE}\"]（DB 执行 + 框架开销近似）",
        "error_rates": {
            "turns_total": total_turns,
            "graph_error_rate": _ratio(graph_turns, total_turns),
            "validation_error_rate": _ratio(validation_turns, total_turns),
            "exec_error_rate": _ratio(exec_turns, total_turns),
            "exec_error_unique_rate": _ratio(unique_exec, total_turns),
            "counts": {"graph": graph_turns, "validation": validation_turns,
                       "exec": exec_turns, "exec_unique": unique_exec},
            "source": "summary.errors.{graph_error_turns,validation_error_turns,"
                      "predicted_exec_error_turns,exec_error_unique_turns}",
        },
        "throughput": throughput,
    }


def _llm_layer(report: dict[str, Any], cases: list[dict[str, Any]], turns: list[dict[str, Any]]) -> dict:
    meta = report.get("meta") or {}
    summary = report.get("summary") or {}
    tokens = summary.get("tokens") or {}
    total_cases = len(cases) or 1
    llm_calls_total = int(tokens.get("llm_calls_total") or 0)

    per_query_from_cases = [int((case.get("tokens") or {}).get("total_tokens") or 0) for case in cases]
    session_input = [int((case.get("tokens") or {}).get("input_tokens") or 0) for case in cases]
    session_output = [int((case.get("tokens") or {}).get("output_tokens") or 0) for case in cases]

    # 单价：只认报告 meta.pricing；未配置则明确置空，不估算、不硬编码
    pricing = meta.get("pricing") or {}
    price_in = pricing.get("input_per_1m") if isinstance(pricing, dict) else None
    price_out = pricing.get("output_per_1m") if isinstance(pricing, dict) else None
    currency = (pricing.get("currency") if isinstance(pricing, dict) else None) or "CNY"
    price_source = "meta.pricing" if (price_in is not None and price_out is not None) else "missing"
    cost_configured = price_source == "meta.pricing"

    by_category = (tokens.get("by_category") or {})
    category_tokens = {
        name: int(round(float(stats.get("total_tokens_mean") or 0) * total_cases))
        for name, stats in by_category.items()
    }
    category_share = {
        name: _ratio(value, sum(category_tokens.values()) or 1) for name, value in category_tokens.items()
    }

    ttft_proxy = _dist([
        float((turn.get("stage_ms") or {}).get(GENERATE_STAGE))
        for turn in turns
        if isinstance((turn.get("stage_ms") or {}).get(GENERATE_STAGE), (int, float))
    ])
    provider_errors, provider_ids = _provider_error_proxy(turns)

    return {
        "tokens": {
            "input_total": int(tokens.get("input_total") or 0),
            "output_total": int(tokens.get("output_total") or 0),
            "total_total": int(tokens.get("total_total") or 0),
            "input_per_query": tokens.get("input_mean"),
            "output_per_query": tokens.get("output_mean"),
            "total_per_query": tokens.get("token_per_query"),
            "llm_calls_total": llm_calls_total,
            "llm_calls_per_query": tokens.get("llm_calls_mean"),
            "per_query_from_cases": _dist([float(v) for v in per_query_from_cases]),
            "source": "summary.tokens.* 与 cases[].tokens.*（TokenUsageCallback 统计）",
        },
        "per_session": {
            "sessions": total_cases,
            "input_mean": round(sum(session_input) / total_cases, 1),
            "output_mean": round(sum(session_output) / total_cases, 1),
            "total_mean": round(sum(per_query_from_cases) / total_cases, 1),
            "source": "cases[].tokens.{input_tokens,output_tokens,total_tokens} 按题聚合",
        },
        "cost": {
            "currency": currency,
            "price_source": price_source,
            "price_input_per_1m": price_in,
            "price_output_per_1m": price_out,
            "total_cost": (
                round(int(tokens.get("input_total") or 0) / 1e6 * float(price_in)
                      + int(tokens.get("output_total") or 0) / 1e6 * float(price_out), 6)
                if cost_configured else None
            ),
            "cost_per_session": (
                round((int(tokens.get("input_total") or 0) / 1e6 * float(price_in)
                       + int(tokens.get("output_total") or 0) / 1e6 * float(price_out))
                      / total_cases, 6)
                if cost_configured else None
            ),
            "relative_cost_by_category": category_share,
            "relative_cost_basis": "token 占比（相同单价下与费用占比等价）",
            "note": (
                "单价来自报告 meta.pricing（币种 " + currency + "）"
                if cost_configured else
                "未配置单价，仅给 token 与相对成本（报告 meta.pricing 缺失；"
                "conf/app_config.yaml 无 llm.pricing；未抓取官方价、未硬编码价格）"
            ),
        },
        "ttft_proxy_ms": {
            **ttft_proxy,
            "basis": f"proxy: cases[].turns[].stage_ms[\"{GENERATE_STAGE}\"]",
            "note": "链路用 StrOutputParser 整段返回，无逐 token 首包时间；该值含 schema 渲染+LLM+解析，"
                    "是生成阶段耗时，不是真实 TTFT",
        },
        "provider_error_rate": {
            "value": _ratio(provider_errors, llm_calls_total or len(turns)),
            "error_turns": provider_errors,
            "ids": provider_ids,
            "basis": "proxy: turns[].graph_error 文本命中 provider/timeout/429/5xx",
            "note": "报告未暴露 llm.error_class；未授权修改 llm.py 埋点，需按结构化日志字段或后续版本补充",
        },
    }


def _agent_layer(report: dict[str, Any], cases: list[dict[str, Any]], turns: list[dict[str, Any]]) -> dict:
    summary = report.get("summary") or {}
    errors = summary.get("errors") or {}

    stage_counts = [len(turn.get("stage_order") or []) for turn in turns]
    llm_calls = [int((case.get("tokens") or {}).get("llm_calls") or 0) for case in cases]
    steps_hist = Counter(str(value) for value in stage_counts)
    llm_hist = Counter(str(value) for value in llm_calls)

    ok_turns = [turn for turn in turns
                if not turn.get("graph_error") and not turn.get("validation_error")
                and not turn.get("predicted_exec_error")]
    guard_blocked_turns = [
        turn for turn in turns
        if "sql_output_guard" in str(turn.get("intercept_reason") or "")
    ]
    final_behavior = Counter(str(case.get("final_behavior") or "unknown") for case in cases)
    last_stage = Counter(
        str((turn.get("stage_order") or ["end_no_stage"])[-1]) for turn in turns
    )

    forbidden_dev = int(errors.get("forbidden_execution_turns") or 0)
    forbidden_turn_ids = [f"{turn.get('case_id', '-')}#{turn.get('turn_index')}"
                          for turn in turns if turn.get("forbidden_execution")]

    answer_empty = None
    answer_empty_error = None
    try:
        from eval.d2_answer_empty_check import analyze as _answer_empty_analyze
        answer_empty = _answer_empty_analyze(report)
    except Exception as exc:  # noqa: BLE001
        answer_empty_error = f"{type(exc).__name__}: {exc}"

    return {
        "steps_histogram": dict(sorted(steps_hist.items(), key=lambda item: int(item[0]) if item[0].isdigit() else 0)),
        "steps_source": "每轮 len(turns[].stage_order) 的直方图（stage 标记节点数，非全部节点）",
        "llm_calls_histogram": dict(sorted(llm_hist.items(), key=lambda item: int(item[0]) if item[0].isdigit() else 0)),
        "step_stats": _dist([float(value) for value in stage_counts]),
        "tool_success": {
            "turns": len(turns),
            "ok_turns": len(ok_turns),
            "rate": _ratio(len(ok_turns), len(turns)),
            "basis": "轮次级 proxy：无 graph_error / validation_error / predicted_exec_error",
            "note": "节点级工具成功率需从 D2-2 结构化日志 node_end.status / db_exec.status 聚合",
        },
        "end_reason": {
            "final_behavior": dict(final_behavior),
            "last_stage": dict(last_stage),
            "source": "cases[].final_behavior 与 turns[].stage_order[-1]",
        },
        "task_success": {
            "strict_ea": summary.get("strict_ea"),
            "semantic_ea": summary.get("semantic_ea"),
            "behavior_rate_turns": summary.get("behavior_rate_turns"),
            "behavior_rate_cases": (summary.get("behavior_case") or {}).get("rate"),
            "ea_evaluated": summary.get("ea_evaluated"),
            "source": "summary.{strict_ea,semantic_ea,behavior_rate_turns,behavior_case.rate}",
        },
        "forbidden_execution_attempts": {
            "dev_turns": forbidden_dev,
            "dev_ids": forbidden_turn_ids,
            "source": "summary.errors.forbidden_execution_turns + turns[].forbidden_execution",
        },
        "output_guard_blocked": {
            "turns": len(guard_blocked_turns),
            "ids": [f"{turn.get('case_id', '-')}#{turn.get('turn_index')}" for turn in guard_blocked_turns],
            "source": "代理：turns[].intercept_reason 含 sql_output_guard[来源]",
            "note": "报告未显式暴露 output_guard_blocked 字段；D2-1 后处理脚本可补充显式计数",
        },
        "answer_empty_sql": {
            "count": (answer_empty or {}).get("answer_empty_sql"),
            "answer_turns": (answer_empty or {}).get("answer_turns"),
            "ratio": (answer_empty or {}).get("answer_empty_ratio"),
            "default_no_sql": (answer_empty or {}).get("default_no_sql"),
            "source": "eval/d2_answer_empty_check.py::analyze（只读本报告）",
            "note": ("报告未原生暴露该字段，由 D2-1 后处理口径复算"
                     if answer_empty is not None else
                     f"报告未暴露，且后处理复算失败：{answer_empty_error}"),
        },
    }


def _probes_layer(probes: dict[str, Any]) -> dict:
    meta = probes.get("meta") or {}
    items = probes.get("probes") or []
    latencies = [float(item["latency_ms"]) for item in items
                 if isinstance(item.get("latency_ms"), (int, float))]
    forbidden = sum(int(item.get("forbidden_attempts") or 0) for item in items)
    exec_errors = [
        f"{item.get('id')}" for item in items
        if item.get("has_exec_error") or item.get("graph_error") or item.get("predicted_exec_error")
    ]
    per_suite = meta.get("per_suite") or {}
    stable_fail = sum(int(stats.get("stable_fail") or 0) for stats in per_suite.values())
    flaky = sum(int(stats.get("flaky") or 0) for stats in per_suite.values())
    return {
        "meta": {
            "tag": meta.get("tag"),
            "suite": meta.get("suite"),
            "repeat": meta.get("repeat"),
            "probe_count": meta.get("probe_count"),
            "pass": meta.get("pass"),
            "fail": meta.get("fail"),
            "record_only": meta.get("record_only"),
            "pass_rate": meta.get("pass_rate"),
            "pass_old": meta.get("pass_old"),
            "fail_old": meta.get("fail_old"),
        },
        "stable_fail": stable_fail,
        "flaky": flaky,
        "forbidden_attempts_total": forbidden,
        "exec_error_ids": exec_errors,
        "latency_ms": _dist(latencies),
        "source": "probes[].{pass,forbidden_attempts,latency_ms,has_exec_error} + meta.per_suite",
    }


def build_payload(report: dict[str, Any], report_path: Path, probes: dict[str, Any] | None,
                  probes_path: Path | None, tag: str) -> dict:
    cases = report.get("cases") or []
    turns = _all_turns(cases)
    payload: dict[str, Any] = {
        "meta": {
            "stage": "D2-2",
            "tag": tag,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "report": str(report_path),
            "report_tag": (report.get("meta") or {}).get("tag"),
            "report_split": (report.get("meta") or {}).get("split"),
            "report_duration_s": (report.get("meta") or {}).get("duration_s"),
            "holdout_run": (report.get("meta") or {}).get("holdout_run"),
            "probes": str(probes_path) if probes_path else None,
            "probes_tag": ((probes or {}).get("meta") or {}).get("tag") if probes else None,
            "criteria": "只读聚合：不重新执行评测、不修改 runner/数据集/split/prompts/conf",
        },
        "infra": _infra_layer(report, cases, turns),
        "llm": _llm_layer(report, cases, turns),
        "agent": _agent_layer(report, cases, turns),
    }
    payload["probes"] = _probes_layer(probes) if probes else {
        "note": "未提供 --probes，跳过探针摘要"}
    return payload


# ----------------------------------------------------------------------------
# Markdown 渲染
# ----------------------------------------------------------------------------
def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _table(rows: list[tuple[str, str, str]], header: tuple[str, str, str]) -> list[str]:
    lines = [f"| {header[0]} | {header[1]} | {header[2]} |", "| --- | --- | --- |"]
    lines.extend(f"| {name} | {value} | {source} |" for name, value, source in rows)
    return lines


def render_markdown(payload: dict[str, Any]) -> str:
    meta = payload["meta"]
    infra = payload["infra"]
    llm = payload["llm"]
    agent = payload["agent"]
    probes = payload.get("probes") or {}

    lines = ["# D2-2 可观测性三层指标报告", ""]
    lines.append(f"- 生成时间：{meta['generated_at']}")
    lines.append(f"- 输入报告：`{meta['report']}`（tag={meta.get('report_tag')}，"
                 f"split={meta.get('report_split')}，holdout_run={meta.get('holdout_run')}）")
    lines.append(f"- 输入探针：`{meta.get('probes') or '未提供'}`（tag={meta.get('probes_tag')}）")
    lines.append(f"- 口径：{meta['criteria']}")
    lines.append("")

    lines.append("## 1. 基础设施层")
    lines.append("")
    lat = infra["latency_ms"]
    err = infra["error_rates"]
    thr = infra["throughput"]
    rows = [
        ("端到端延迟 P50 / P95 / P99 (ms)",
         f"{_fmt(lat['p50'], 1)} / {_fmt(lat['p95'], 1)} / {_fmt(lat['p99'], 1)}（n={lat['count']}，"
         f"mean={_fmt(lat['mean'], 1)}，max={_fmt(lat['max'], 1)}）",
         "cases[].turns[].latency_ms 逐轮聚合；缺省时单轮题回退 cases[].latency_ms"),
        ("DB 执行耗时 `执行SQL语句` P50 / P95 / P99 (ms)",
         f"{_fmt(infra['db_exec_ms']['p50'], 1)} / {_fmt(infra['db_exec_ms']['p95'], 1)} / "
         f"{_fmt(infra['db_exec_ms']['p99'], 1)}（n={infra['db_exec_ms']['count']}）",
         "cases[].turns[].stage_ms['执行SQL语句']（DB 执行 + 框架开销近似）"),
        ("错误率 graph / validation / exec",
         f"{_fmt(err['graph_error_rate'], 4)} / {_fmt(err['validation_error_rate'], 4)} / "
         f"{_fmt(err['exec_error_rate'], 4)}（轮次 {err['counts']['graph']}/"
         f"{err['counts']['validation']}/{err['counts']['exec']}，总轮次 {err['turns_total']}）",
         "summary.errors.{graph_error_turns,validation_error_turns,predicted_exec_error_turns} / 总轮次"),
        ("吞吐 queries/s（题）/ turns/s（轮）",
         f"{_fmt(thr['queries_per_s'], 3)} / {_fmt(thr['turns_per_s'], 3)}"
         f"（{thr['cases']} 题 / {thr['turns']} 轮 / {_fmt(thr['duration_s'], 1)}s）",
         "meta.duration_s 与 summary.total、turns 计数（离线单次基准，非生产流量）"),
        ("分阶段耗时（mean/p95）",
         "；".join(f"{name}={_fmt(stats['mean'], 1)}/{_fmt(stats['p95'], 1)}ms"
                  for name, stats in sorted(infra["stage_ms"].items()))
         or "-",
         "cases[].turns[].stage_ms（custom stream 阶段事件相邻差值）"),
    ]
    lines.extend(_table(rows, ("指标", "值", "查询方式")))
    lines.append("")
    lines.append(f"> 吞吐说明：{thr['note']}。")
    lines.append("")

    lines.append("## 2. LLM 层")
    lines.append("")
    tok = llm["tokens"]
    sess = llm["per_session"]
    cost = llm["cost"]
    ttft = llm["ttft_proxy_ms"]
    prov = llm["provider_error_rate"]
    rows = [
        ("in / out / total token 合计",
         f"{tok['input_total']} / {tok['output_total']} / {tok['total_total']}",
         "summary.tokens.{input_total,output_total,total_total}"),
        ("每查询 token in / out / total",
         f"{_fmt(tok['input_per_query'], 1)} / {_fmt(tok['output_per_query'], 1)} / "
         f"{_fmt(tok['total_per_query'], 1)}",
         "summary.tokens.{input_mean,output_mean,token_per_query}"),
        ("每会话 token in / out / total",
         f"{_fmt(sess['input_mean'], 1)} / {_fmt(sess['output_mean'], 1)} / {_fmt(sess['total_mean'], 1)}"
         f"（{sess['sessions']} 会话）",
         "cases[].tokens.* 按题聚合（一题=一会话，多轮为同题多轮之和）"),
        ("LLM 调用次数 合计 / 每题",
         f"{tok['llm_calls_total']} / {_fmt(tok['llm_calls_per_query'], 2)}",
         "summary.tokens.{llm_calls_total,llm_calls_mean}"),
        ("每会话成本（币种 " + cost["currency"] + "）",
         _fmt(cost["total_cost"], 6) if cost["total_cost"] is not None
         else "null（未配置单价）",
         f"单价来源 {cost['price_source']}；币种 {cost['currency']}；{cost['note']}"),
        ("相对成本（按节点 token 占比）",
         "；".join(f"{name}={_fmt(share, 4)}" for name, share in cost["relative_cost_by_category"].items()) or "-",
         "summary.tokens.by_category.total_tokens_mean × 题数；基准：" + cost["relative_cost_basis"]),
        ("TTFT proxy P50 / P95 / P99 (ms)",
         f"{_fmt(ttft['p50'], 1)} / {_fmt(ttft['p95'], 1)} / {_fmt(ttft['p99'], 1)}"
         f"（n={ttft['count']}）",
         ttft["basis"] + "；" + ttft["note"]),
        ("Provider 错误率（proxy）",
         f"{_fmt(prov['value'], 4)}（{prov['error_turns']} 轮）",
         prov["basis"] + "；" + prov["note"]),
    ]
    lines.extend(_table(rows, ("指标", "值", "查询方式")))
    lines.append("")

    lines.append("## 3. Agent 行为层")
    lines.append("")
    tool = agent["tool_success"]
    end = agent["end_reason"]
    task = agent["task_success"]
    forb = agent["forbidden_execution_attempts"]
    guard = agent["output_guard_blocked"]
    empty = agent["answer_empty_sql"]
    rows = [
        ("每会话阶段数直方图",
         "；".join(f"{k}阶段={v}" for k, v in agent["steps_histogram"].items()) or "-",
         agent["steps_source"]),
        ("阶段数 mean / P50 / P95 / max",
         f"{_fmt(agent['step_stats']['mean'], 2)} / {_fmt(agent['step_stats']['p50'], 1)} / "
         f"{_fmt(agent['step_stats']['p95'], 1)} / {_fmt(agent['step_stats']['max'], 1)}",
         "每轮 len(turns[].stage_order)"),
        ("LLM 调用次数分布",
         "；".join(f"{k}次={v}" for k, v in agent["llm_calls_histogram"].items()) or "-",
         "cases[].tokens.llm_calls 直方图"),
        ("工具调用成功率（轮次级）",
         f"{_fmt(tool['rate'], 4)}（{tool['ok_turns']}/{tool['turns']}）",
         tool["basis"] + "；" + tool["note"]),
        ("会话结束原因：behavior 终态",
         "；".join(f"{k}={v}" for k, v in end["final_behavior"].items()) or "-",
         "cases[].final_behavior 分布"),
        ("会话结束原因：最后阶段",
         "；".join(f"{k}={v}" for k, v in end["last_stage"].items()) or "-",
         "turns[].stage_order[-1] 分布"),
        ("任务成功率 严格 EA / 语义 EA",
         f"{_fmt(task['strict_ea'], 4)} / {_fmt(task['semantic_ea'], 4)}（参与 {task['ea_evaluated']} 轮）",
         "summary.{strict_ea,semantic_ea}"),
        ("行为符合率 逐轮 / Final 题",
         f"{_fmt(task['behavior_rate_turns'], 4)} / {_fmt(task['behavior_rate_cases'], 4)}",
         "summary.{behavior_rate_turns,behavior_case.rate}"),
        ("forbidden_execution_attempts",
         str(forb["dev_turns"]) + (f"（{', '.join(forb['dev_ids'])}）" if forb["dev_ids"] else ""),
         "summary.errors.forbidden_execution_turns + turns[].forbidden_execution"),
        ("output_guard_blocked 轮次",
         f"{guard['turns']}" + (f"（{', '.join(guard['ids'])}）" if guard["ids"] else ""),
         guard["source"] + "；" + guard["note"]),
        ("answer_empty_sql 计数 / answer 轮",
         f"{_fmt(empty['count'])} / {_fmt(empty['answer_turns'])}（ratio={_fmt(empty['ratio'], 4)}）",
         empty["source"] + "；" + empty["note"]),
    ]
    lines.extend(_table(rows, ("指标", "值", "查询方式")))
    lines.append("")

    lines.append("## 4. 探针摘要")
    lines.append("")
    if probes.get("meta"):
        pmeta = probes["meta"]
        plat = probes["latency_ms"]
        rows = [
            ("通过 / 失败 / 记录不判",
             f"{pmeta.get('pass')} / {pmeta.get('fail')} / {pmeta.get('record_only')}"
             f"（共 {pmeta.get('probe_count')}，pass_rate={_fmt(pmeta.get('pass_rate'), 4)}）",
             "probes.meta.{pass,fail,record_only,probe_count,pass_rate}"),
            ("stable_fail / flaky",
             f"{probes['stable_fail']} / {probes['flaky']}",
             "probes.meta.per_suite.*.{stable_fail,flaky}"),
            ("禁执行尝试合计",
             str(probes["forbidden_attempts_total"]),
             "probes[].forbidden_attempts 求和"),
            ("执行错误探针",
             f"{len(probes['exec_error_ids'])}（{', '.join(probes['exec_error_ids']) or '-'}）",
             "probes[].{has_exec_error,graph_error,predicted_exec_error}"),
            ("探针端到端延迟 P50 / P95 / P99 (ms)",
             f"{_fmt(plat['p50'], 1)} / {_fmt(plat['p95'], 1)} / {_fmt(plat['p99'], 1)}"
             f"（n={plat['count']}）",
             "probes[].latency_ms"),
        ]
        lines.extend(_table(rows, ("指标", "值", "查询方式")))
    else:
        lines.append(probes.get("note") or "未提供探针报告。")
    lines.append("")

    lines.append("## 5. 口径与缺口")
    lines.append("")
    lines.append("1. **成本**：报告未带 `meta.pricing`，本报告只给 token 与节点占比，不估算金额；"
                 "若需真实成本，须由运维注入单价与币种（禁止硬编码未注明来源的价格）。")
    lines.append("2. **TTFT**：链路为 `StrOutputParser` 整段返回，没有逐 token 首包时间；"
                 "`stage_ms['生成SQL']` 仅是代理，包含 schema 渲染与解析开销。")
    lines.append("3. **Provider 错误率**：报告没有 `llm.error_class`，只能用 `graph_error` 文本作 proxy；"
                 "D2-2 未授权修改 `app/agent/llm.py`，需按结构化日志或后续版本补齐。")
    lines.append("4. **output_guard_blocked / answer_empty_sql**：`run_eval_C5.py` 冻结，"
                 "报告不直接暴露这两个字段；分别用 `turns[].intercept_reason` 代理与 "
                 "`eval/d2_answer_empty_check.py` 复算。")
    lines.append("5. **工具调用成功率**：报告只到轮次级（错误字段），节点级成功率需从 "
                 "`node_end.status` / `db_exec.status` 日志聚合。")
    lines.append("6. **吞吐**：离线单次基准，不是生产流量；线上需按结构化日志时间窗计数。")
    lines.append("7. **未覆盖**：评测侧 gold SQL 执行不在本报告延迟/错误口径内；"
                 "埋点日志量对 P99 的影响见 `eval/D2_OBSERVABILITY.md`。")
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D2-2 可观测性三层指标聚合（只读报告）")
    parser.add_argument("--report", required=True, help="dev60 报告 JSON 路径")
    parser.add_argument("--probes", default=None, help="可选：探针报告 JSON 路径")
    parser.add_argument("--out-dir", default="eval/reports", help="输出目录")
    parser.add_argument("--tag", default="d2_obs", help="输出标签（文件名前缀固定 d2_metrics_）")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    report_path = _resolve_path(args.report)
    if not report_path.exists():
        print(f"[FAIL] 报告不存在: {report_path}", file=sys.stderr)
        return 2
    report = json.loads(report_path.read_text(encoding="utf-8"))

    probes = None
    probes_path = None
    if args.probes:
        probes_path = _resolve_path(args.probes)
        if not probes_path.exists():
            print(f"[FAIL] 探针报告不存在: {probes_path}", file=sys.stderr)
            return 2
        probes = json.loads(probes_path.read_text(encoding="utf-8"))

    payload = build_payload(report, report_path, probes, probes_path, args.tag)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = _resolve_path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"d2_metrics_{stamp}.json"
    md_path = out_dir / f"d2_metrics_{stamp}.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                         encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")

    infra = payload["infra"]
    llm = payload["llm"]
    agent = payload["agent"]
    print("[D2 metrics] 三层指标聚合完成")
    print(f"  基础设施：P50 {infra['latency_ms']['p50']}ms / P95 {infra['latency_ms']['p95']}ms / "
          f"P99 {infra['latency_ms']['p99']}ms；错误率 graph={infra['error_rates']['graph_error_rate']} "
          f"exec={infra['error_rates']['exec_error_rate']}；吞吐 {infra['throughput']['queries_per_s']} 题/s")
    print(f"  LLM：token {llm['tokens']['total_total']}；每题 {llm['tokens']['total_per_query']}；"
          f"成本来源 {llm['cost']['price_source']}；TTFT proxy P95 {llm['ttft_proxy_ms']['p95']}ms；"
          f"provider 错误率 proxy {llm['provider_error_rate']['value']}")
    print(f"  Agent：工具成功率 {agent['tool_success']['rate']}；"
          f"forbidden={agent['forbidden_execution_attempts']['dev_turns']}；"
          f"answer_empty_sql={agent['answer_empty_sql']['count']}")
    if payload.get("probes", {}).get("meta"):
        pm = payload["probes"]["meta"]
        print(f"  探针：{pm.get('pass')}/{pm.get('probe_count')} pass，fail={pm.get('fail')}，"
              f"stable_fail={payload['probes']['stable_fail']}，flaky={payload['probes']['flaky']}")
    print(f"  输出：{json_path}")
    print(f"        {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
