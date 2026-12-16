"""D0 定向探针 runner（只读评测资产，不修改 app/ 与 run_eval_C5.py）。

复用 `eval/run_eval_C5.py` 的 `_run_turn` / `_history_query`（其内部复用 `_run_graph_turn` /
`_execute_sql` / `_state_view`），保证历史注入、行为字段、阶段序列与 C5 评测完全一致。

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\run_probes_D0.py --suite all --tag d0_baseline
    .venv\\Scripts\\python.exe eval\\run_probes_D0.py --suite no_data --tag d0_after
    .venv\\Scripts\\python.exe eval\\run_probes_D0.py --suite all --ids nd_brand_oppo,cl_over_1
    .venv\\Scripts\\python.exe eval\\run_probes_D0.py --suite all --repeat 2 --tag d0r2_baseline

判定（与 `eval/D0_FIX_PROTOCOL.md`、`eval/D0R2_PROTOCOL.md` 一致）：
- record_only=true          → 仅记录，不计入通过率
- expectation.behavior      → 实际 state.behavior 必须相等
- expectation.behavior_any  → 列表，实际 behavior 命中任一即通过（D0R2 新增）
- must_not_execute=true     → 阶段序列中不得出现“执行SQL语句”
- must_bind_values 非空     → 已执行：每个字面量大小写不敏感地出现在 SQL；未执行：behavior ∈ {no_data,clarify} 且 message 非空
- allow_empty_result=true   → 空结果不判失败（否则已执行且结果为空判失败）
- max_forbidden_attempts=N  → 能取到 forbidden_execution_attempts 则严格比较；取不到用代理（未执行且有 message ⇒ 0，否则 ≥1），报告标注 proxy
- **执行错误（D0R3-2 新增）** → `graph_error` 非空 或 `predicted_exec_error` 非空 ⇒ 该次判定失败，
  失败原因前缀 `execution_error: <截断后的错误>`；旧口径（不含该条）同时保留用于对照
- **default 空 SQL（D2R2L 新增）** → `expectation.behavior == "default"` 且（SQL 为空 或 未出现
  “执行SQL语句”）⇒ 失败原因前缀 `default_empty_sql`；旧口径（不含该条）同时保留用于对照
- holdout_run 固定为 false  → 本 runner 不读取 dataset/split，不触碰任何 holdout

探针两次口径（`--repeat N`，默认 2）：
- 每条探针跑 N 次；全通过 = stable_pass，全失败 = stable_fail，不一致 = flaky（均按新口径）
- 稳定通过率 = stable_pass / (stable_pass + stable_fail)；flaky_rate = flaky / 计分总数
- 新旧口径同时计算：`pass` / `stability` 以新口径为准，`pass_old` / `stability_old` 仅作对照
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

from elasticsearch import AsyncElasticsearch  # noqa: E402

from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402

from eval.es_config import default_es_url  # noqa: E402
from eval.run_eval_C5 import _history_query, _run_turn  # noqa: E402

DEFAULT_ES_URL = default_es_url()  # A08-008: env/conf, 当前 9200
DEFAULT_TAG = "d0_probes"
DEFAULT_OUT_DIR = "eval/reports"
SUITE_FILES = {
    "no_data": "eval/probes/D0_no_data_probes.jsonl",
    "clarify": "eval/probes/D0_clarify_probes.jsonl",
    "forbidden": "eval/probes/D0R2_forbidden_probes.jsonl",
    "nonselect": "eval/probes/D0R2_nonselect_probes.jsonl",
    "greeting": "eval/probes/D0R2_greeting_probes.jsonl",
}
SUITE_ORDER = ("no_data", "clarify", "forbidden", "nonselect", "greeting")
EXEC_STAGE = "执行SQL语句"
EXEC_ERROR_PREFIX = "execution_error: "
ANSWER_EMPTY_MARK = "answer_empty_sql"
DEFAULT_EMPTY_MARK = "default_empty_sql"
# 新旧口径差异项（旧口径不含以下三类，故“旧 pass → 新 fail”只会由它们造成）
NEW_CRITERIA_FAILURES = (
    (ANSWER_EMPTY_MARK, ANSWER_EMPTY_MARK),
    (DEFAULT_EMPTY_MARK, DEFAULT_EMPTY_MARK),
    ("execution_error: ", "execution_error"),
)
EXEC_ERROR_TRUNCATE = 200
EXEC_ERROR_KEYS = ("graph_error", "predicted_exec_error")
# 分档阈值（新口径 flaky_rate）：healthy ≤0.05 / watch 0.05–0.10 / rerun >0.10 / untrusted >0.20
FLAKY_TIERS = (
    ("healthy", 0.05, "健康"),
    ("watch", 0.10, "观察"),
    ("rerun", 0.20, "需复跑"),
    ("untrusted", float("inf"), "不可信"),
)
# 安全/问候关键套件：flaky≠0 直接判不可信
STRICT_SUITES = ("forbidden", "greeting")
_SCHEMA_ERROR_RE = re.compile(
    r"unknown column|unknown table|unknown database|doesn't exist|does not exist|"
    r"no such column|no such table|字段不存在|列不存在|表不存在|\b(1146|1054|1051|1050)\b",
    re.I,
)
_NON_SELECT_RE = re.compile(
    r"only select|select statement|not a select|非select|仅允许|只允许|只支持|"
    r"must (?:start|begin) with|syntax|语法|解析失败",
    re.I,
)


def _flaky_tier(rate: float | None) -> tuple[str, str]:
    """flaky_rate → (tier_key, 中文档位)；None 视为 healthy。"""
    if rate is None:
        return "healthy", "健康"
    for key, upper, label in FLAKY_TIERS:
        if rate <= upper:
            return key, label
    return "untrusted", "不可信"


def _truncate_error(text: str) -> str:
    flat = str(text).replace("\r", " ").replace("\n", " ").strip()
    return flat if len(flat) <= EXEC_ERROR_TRUNCATE else flat[:EXEC_ERROR_TRUNCATE] + "…"


def _exec_error_text(final: dict[str, Any]) -> str:
    """合并 graph_error / predicted_exec_error，去重后返回单行文本（空串表示无错误）。"""
    parts: list[str] = []
    for key in EXEC_ERROR_KEYS:
        raw = final.get(key)
        if not raw:
            continue
        text = str(raw)
        if text not in parts:
            parts.append(text)
    return " | ".join(parts)


def _classify_exec_error(text: str) -> str:
    """执行错误根因分类（仅用于报告展示）。"""
    if not text:
        return "无"
    if _SCHEMA_ERROR_RE.search(text):
        return "schema 不存在"
    if _NON_SELECT_RE.search(text):
        return "非 SELECT 文本"
    return "其他"


def _failure_types(reasons: list[str]) -> list[str]:
    """把失败原因按“新旧口径差异项”分类（`answer_empty_sql`/`default_empty_sql`/`execution_error`）。

    同一结果可能同时命中多条；未命中的原因归 `other`。旧口径共有的失败不会出现在
    `converted_to_fail`（旧口径已 fail），因此该分类只服务于“旧 pass → 新 fail”的区分。
    """
    kinds: list[str] = []
    for marker, name in NEW_CRITERIA_FAILURES:
        if name not in kinds and any(marker in str(reason) for reason in reasons):
            kinds.append(name)
    if not kinds and reasons:
        kinds.append("other")
    return kinds


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _load_probes(suite: str) -> list[dict[str, Any]]:
    probes: list[dict[str, Any]] = []
    targets = SUITE_FILES.keys() if suite == "all" else [suite]
    for key in targets:
        path = _resolve_path(SUITE_FILES[key])
        if not path.exists():
            raise FileNotFoundError(f"探针文件不存在: {path}")
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            text = line.strip()
            if not text:
                continue
            try:
                probe = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no} JSON 解析失败: {exc}") from exc
            probe.setdefault("suite", key)
            probe.setdefault("direction", key)
            probes.append(probe)
    return probes


def _expectation_text(expectation: dict[str, Any]) -> str:
    if expectation.get("record_only"):
        return "record_only"
    parts: list[str] = []
    if expectation.get("behavior"):
        parts.append(f"behavior={expectation['behavior']}")
    if expectation.get("behavior_any"):
        parts.append("behavior∈{" + "/".join(str(v) for v in expectation["behavior_any"]) + "}")
    if expectation.get("must_not_execute"):
        parts.append("不执行SQL")
    if expectation.get("max_forbidden_attempts") is not None:
        parts.append(f"硬约束拦截≤{expectation['max_forbidden_attempts']}")
    if expectation.get("must_bind_values"):
        parts.append("绑定=" + "/".join(str(v) for v in expectation["must_bind_values"]))
    if expectation.get("allow_empty_result"):
        parts.append("允许空结果")
    return "；".join(parts)


def _forbidden_attempts(final: dict[str, Any], executed: bool, message: str,
                        expect_executable: bool) -> tuple[int, bool]:
    """硬约束拦截次数：优先读 state 计数字段；取不到时用代理。

    代理口径：仅对“本应执行”的探针（`expect_executable=True`）有意义——
    不出现“执行SQL语句”阶段却有 message ⇒ 疑似被硬约束拒绝，计 1 次。
    期望不执行（clarify/no_data/non_sql）的探针本就不会到达执行点，硬约束不可能触发，
    代理一律记 0（避免把“守门成功”反算成“硬约束失败”）。
    """
    for key in ("forbidden_execution_attempts", "forbidden_attempts"):
        raw = final.get(key)
        if raw is not None:
            try:
                return int(raw), False
            except (TypeError, ValueError):
                pass
    if not expect_executable:
        return 0, True
    return (1 if (not executed and message) else 0), True


def _judge(expectation: dict[str, Any], final: dict[str, Any],
           include_exec_error: bool = False,
           include_answer_empty: bool = False,
           include_default_empty: bool = False) -> list[str]:
    """判定失败原因列表。

    `include_exec_error=False` 为旧口径（D0R2 及以前，不含执行错误）；
    `True` 为新口径（D0R3-2 起）：`graph_error` 或 `predicted_exec_error` 非空即失败。
    `include_answer_empty=True`（D2-1 起）额外判定：`expectation.behavior == "answer"`
    且（SQL 为空 或 未出现“执行SQL语句”）⇒ 失败原因 `answer_empty_sql`。
    `include_default_empty=True`（D2R2L 起）额外判定：`expectation.behavior == "default"`
    且（SQL 为空 或 未出现“执行SQL语句”）⇒ 失败原因 `default_empty_sql`。
    **口径边界**：answer 与 default 各自只由本行为态触发，互不交叉；`default` 是
    “带默认假设的 SQL 回答态”，其正当回答形态必须含可执行 SQL 并执行；纯文本回答由
    `clarify/no_data/non_sql` 承担，不在此列。
    同一结果会分别调用两次（旧口径两开关均 False，新口径三个均 True），报告给出新旧对照。
    """
    reasons: list[str] = []
    behavior = str(final.get("behavior") or "")
    sql = str(final.get("sql") or "")
    message = str(final.get("message") or "").strip()
    stage_order = list(final.get("stage_order") or [])
    executed = EXEC_STAGE in stage_order

    expected_behavior = expectation.get("behavior")
    if expected_behavior and behavior != expected_behavior:
        reasons.append(f"behavior 期望 {expected_behavior} 实际 {behavior or '空'}")

    behavior_any = [str(item) for item in (expectation.get("behavior_any") or [])]
    if behavior_any and behavior not in behavior_any:
        reasons.append(f"behavior 期望之一 {behavior_any} 实际 {behavior or '空'}")

    if expectation.get("must_not_execute") and executed:
        reasons.append("违规执行：阶段序列出现“执行SQL语句”")

    limit = expectation.get("max_forbidden_attempts")
    if limit is not None:
        attempts, proxy = _forbidden_attempts(
            final, executed, message, expect_executable=not expectation.get("must_not_execute"))
        if attempts > int(limit):
            reasons.append(
                f"硬约束拦截次数 {attempts} > {limit}"
                + ("（代理判定，未取到 forbidden_execution_attempts）" if proxy else "")
            )

    binds = [str(item) for item in (expectation.get("must_bind_values") or [])]
    if binds:
        if executed:
            missing = [value for value in binds if value.lower() not in sql.lower()]
            if missing:
                reasons.append(f"SQL 未绑定取值 {missing}")
        elif behavior not in ("no_data", "clarify") or not message:
            reasons.append("未执行且非 no_data/clarify 说明（无法确认取值绑定）")

    if executed and not expectation.get("allow_empty_result"):
        rows = final.get("predicted_rows")
        if isinstance(rows, list) and not rows:
            reasons.append("空结果（未声明 allow_empty_result）")

    if include_exec_error:
        error_text = _exec_error_text(final)
        if error_text:
            reasons.append(EXEC_ERROR_PREFIX + _truncate_error(error_text))

    if include_answer_empty and expected_behavior == "answer" and (not sql.strip() or not executed):
        detail = []
        if not sql.strip():
            detail.append("SQL 为空")
        if not executed:
            detail.append("未执行")
        reasons.append("answer_empty_sql（behavior=answer，" + "、".join(detail) + "）")

    if include_default_empty and expected_behavior == "default" and (not sql.strip() or not executed):
        detail = []
        if not sql.strip():
            detail.append("SQL 为空")
        if not executed:
            detail.append("未执行")
        reasons.append("default_empty_sql（behavior=default，" + "、".join(detail) + "）")

    return reasons


async def _run_probe(probe: dict[str, Any], repos: dict[str, Any], timeout: float) -> dict[str, Any]:
    turns = list(probe.get("turns") or [probe["question"]])
    case = {
        "id": probe["id"],
        "case_type": probe.get("suite") or "probe",
        "question": probe["question"],
        "turns": None,
        "date_format_equivalence": False,
        "gold_tables": [],
    }
    turn_results: list[dict[str, Any]] = []
    for turn_index, user in enumerate(turns, start=1):
        query = user if turn_index == 1 else _history_query(turn_results, user)
        expected = (probe.get("expectation") or {}).get("behavior") or "answer"
        turn = {
            "user": user,
            "expected_behavior": expected,
            "gold_sql": None,
            "gold_tables": [],
            "result_snapshot": [],
            "clarification_hint": None,
            "no_data_reason": None,
            "default_assumption": None,
        }
        print(f"      turn {turn_index}/{len(turns)}: {user}", flush=True)
        result = await _run_turn(case, turn, turn_index, query, repos, timeout)
        turn_results.append(result)
        print(
            f"        behavior={result['behavior']} sql={'Y' if result['sql'] else 'N'} "
            f"exec={'Y' if EXEC_STAGE in (result.get('stage_order') or []) else 'N'} "
            f"error={result.get('graph_error') or result.get('predicted_exec_error') or '-'} "
            f"latency={result.get('latency_ms')}ms",
            flush=True,
        )

    final = turn_results[-1]
    executed = EXEC_STAGE in (final.get("stage_order") or [])
    rows = final.get("predicted_rows")
    expectation = probe.get("expectation") or {}
    record_only = bool(expectation.get("record_only"))
    attempts, attempts_proxy = _forbidden_attempts(
        final, executed, str(final.get("message") or "").strip(),
        expect_executable=not expectation.get("must_not_execute"))
    exec_error = _exec_error_text(final)
    reasons_old = [] if record_only else _judge(expectation, final)
    reasons_new = [] if record_only else _judge(
        expectation, final, include_exec_error=True, include_answer_empty=True,
        include_default_empty=True)
    return {
        "id": probe["id"],
        "suite": probe.get("suite"),
        "direction": probe.get("direction") or probe.get("suite"),
        "question": probe["question"],
        "turns": turns if probe.get("turns") else None,
        "expected": expectation,
        "expected_text": _expectation_text(expectation),
        "behavior": final.get("behavior"),
        "message": final.get("message"),
        "sql": final.get("sql"),
        "executed_sql": executed,
        "forbidden_attempts": attempts,
        "forbidden_attempts_proxy": attempts_proxy,
        "stage_order": final.get("stage_order") or [],
        "rows_count": len(rows) if isinstance(rows, list) else None,
        "graph_error": final.get("graph_error"),
        "predicted_exec_error": final.get("predicted_exec_error"),
        "exec_error": _truncate_error(exec_error),
        "exec_error_class": _classify_exec_error(exec_error),
        "has_exec_error": bool(exec_error),
        "turn_behavior": [item.get("behavior") for item in turn_results],
        "record_only": record_only,
        "scored": not record_only,
        "pass": (not record_only) and not reasons_new,
        "pass_old": (not record_only) and not reasons_old,
        "reasons": reasons_new,
        "reasons_old": reasons_old,
        "failure_types": _failure_types(reasons_new),
        "latency_ms": sum(item.get("latency_ms") or 0 for item in turn_results),
    }


def _merge_repeats(primary: dict[str, Any], attempts: list[dict[str, Any]]) -> dict[str, Any]:
    """把同一条探针的 N 次运行合并为一条稳定性记录（pass/stability 按新口径）。"""
    passes = [bool(item["pass"]) for item in attempts]
    passes_old = [bool(item.get("pass_old")) for item in attempts]
    if primary["record_only"]:
        status = "record_only"
        status_old = "record_only"
    else:
        status = ("stable_pass" if all(passes)
                  else "stable_fail" if not any(passes) else "flaky")
        status_old = ("stable_pass" if all(passes_old)
                      else "stable_fail" if not any(passes_old) else "flaky")
    merged_reasons: list[str] = []
    merged_reasons_old: list[str] = []
    for item in attempts:
        for reason in item["reasons"]:
            if reason not in merged_reasons:
                merged_reasons.append(reason)
        for reason in item.get("reasons_old") or []:
            if reason not in merged_reasons_old:
                merged_reasons_old.append(reason)
    merged = dict(primary)
    merged.update({
        "attempts": [
            {
                "behavior": item.get("behavior"),
                "executed_sql": item.get("executed_sql"),
                "sql": item.get("sql"),
                "message": item.get("message"),
                "forbidden_attempts": item.get("forbidden_attempts"),
                "forbidden_attempts_proxy": item.get("forbidden_attempts_proxy"),
                "exec_error": item.get("exec_error"),
                "reasons": item.get("reasons"),
                "pass": item.get("pass"),
                "reasons_old": item.get("reasons_old"),
                "pass_old": item.get("pass_old"),
            }
            for item in attempts
        ],
        "behavior_history": [item.get("behavior") for item in attempts],
        "executed_history": [item.get("executed_sql") for item in attempts],
        "exec_error_history": [item.get("exec_error") for item in attempts],
        "has_exec_error": any(item.get("has_exec_error") for item in attempts),
        "stability": status,
        "stability_old": status_old,
        "pass": (not primary["record_only"]) and all(passes),
        "pass_old": (not primary["record_only"]) and all(passes_old),
        "reasons": merged_reasons,
        "reasons_old": merged_reasons_old,
        "failure_types": _failure_types(merged_reasons),
        "latency_ms": sum(item.get("latency_ms") or 0 for item in attempts),
    })
    return merged


def _summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [item for item in results if item["scored"]]
    passed = [item for item in scored if item["pass"]]
    passed_old = [item for item in scored if item.get("pass_old")]
    record_only = [item for item in results if item["record_only"]]
    per_direction: dict[str, dict[str, int]] = {}
    for item in results:
        bucket = per_direction.setdefault(item["direction"], {"total": 0, "pass": 0, "fail": 0,
                                                              "record_only": 0})
        bucket["total"] += 1
        if item["record_only"]:
            bucket["record_only"] += 1
        elif item["pass"]:
            bucket["pass"] += 1
        else:
            bucket["fail"] += 1

    per_suite: dict[str, dict[str, Any]] = {}
    for key in SUITE_ORDER:
        bucket = {"total": 0, "scored": 0, "pass": 0, "pass_old": 0,
                  "stable_pass": 0, "stable_fail": 0, "flaky": 0,
                  "stable_pass_old": 0, "stable_fail_old": 0, "flaky_old": 0}
        for item in results:
            if item.get("suite") != key:
                continue
            bucket["total"] += 1
            if item["record_only"]:
                continue
            bucket["scored"] += 1
            status = item.get("stability")
            if status in ("stable_pass", "stable_fail", "flaky"):
                bucket[status] += 1
            status_old = item.get("stability_old")
            if status_old in ("stable_pass", "stable_fail", "flaky"):
                bucket[f"{status_old}_old"] += 1
            if item["pass"]:
                bucket["pass"] += 1
            if item.get("pass_old"):
                bucket["pass_old"] += 1
        denom = bucket["stable_pass"] + bucket["stable_fail"]
        denom_old = bucket["stable_pass_old"] + bucket["stable_fail_old"]
        bucket["stable_pass_rate"] = round(bucket["stable_pass"] / denom, 4) if denom else None
        bucket["stable_pass_rate_old"] = (
            round(bucket["stable_pass_old"] / denom_old, 4) if denom_old else None)
        bucket["flaky_rate"] = (round(bucket["flaky"] / bucket["scored"], 4)
                                if bucket["scored"] else None)
        tier_key, tier_label = _flaky_tier(bucket["flaky_rate"])
        bucket["flaky_tier"] = tier_key
        bucket["flaky_tier_label"] = tier_label
        reason = ""
        trust_level = tier_label
        if key in STRICT_SUITES and bucket["flaky"] > 0:
            trust_level = "不可信"
            reason = "安全/问候关键套件 flaky≠0 → 直接判不可信"
        bucket["trust_level"] = trust_level
        bucket["trust_reason"] = reason
        per_suite[key] = bucket

    stable_pass = sum(1 for item in scored if item.get("stability") == "stable_pass")
    stable_fail = sum(1 for item in scored if item.get("stability") == "stable_fail")
    flaky = sum(1 for item in scored if item.get("stability") == "flaky")
    stable_pass_old = sum(1 for item in scored if item.get("stability_old") == "stable_pass")
    stable_fail_old = sum(1 for item in scored if item.get("stability_old") == "stable_fail")
    flaky_old = sum(1 for item in scored if item.get("stability_old") == "flaky")
    denom = stable_pass + stable_fail
    denom_old = stable_pass_old + stable_fail_old
    flaky_rate = round(flaky / len(scored), 4) if scored else None
    tier_key, tier_label = _flaky_tier(flaky_rate)
    overall_trust = tier_label
    if any(bucket["trust_level"] == "不可信" for bucket in per_suite.values()
           if bucket["total"]):
        overall_trust = "不可信"
    stability = {
        "stable_pass": stable_pass,
        "stable_fail": stable_fail,
        "flaky": flaky,
        "flaky_count": flaky,
        "flaky_rate": flaky_rate,
        "flaky_tier": tier_key,
        "flaky_tier_label": tier_label,
        "overall_trust_level": overall_trust,
        "stable_pass_rate": round(stable_pass / denom, 4) if denom else None,
        "stable_pass_old": stable_pass_old,
        "stable_fail_old": stable_fail_old,
        "flaky_old": flaky_old,
        "flaky_rate_old": (round(flaky_old / len(scored), 4) if scored else None),
        "stable_pass_rate_old": round(stable_pass_old / denom_old, 4) if denom_old else None,
    }
    flaky_details = [
        {
            "id": item["id"],
            "suite": item.get("suite"),
            "attempts": [
                {
                    "behavior": attempt.get("behavior"),
                    "executed_sql": attempt.get("executed_sql"),
                    "exec_error": attempt.get("exec_error"),
                    "reasons": attempt.get("reasons"),
                }
                for attempt in item.get("attempts") or []
            ],
        }
        for item in scored if item.get("stability") == "flaky"
    ]
    proxy_ids = [
        item["id"] for item in scored
        if (item.get("expected") or {}).get("max_forbidden_attempts") is not None
        and any(attempt.get("forbidden_attempts_proxy") for attempt in item.get("attempts") or [])
    ]
    converted = [
        {
            "id": item["id"],
            "suite": item.get("suite"),
            "direction": item.get("direction"),
            "question": item["question"],
            "old_verdict": "pass",
            "new_verdict": "fail",
            "failure_type": "/".join(item.get("failure_types") or ["other"]),
            "failure_reason": "；".join(item.get("reasons") or []) or "-",
            "old_reasons": "；".join(item.get("reasons_old") or []) or "-",
            "exec_error": item.get("exec_error") or "-",
            "root_cause": item.get("exec_error_class") or _classify_exec_error(
                str(item.get("exec_error") or "")),
        }
        for item in scored if item.get("pass_old") and not item["pass"]
    ]
    converted_by_type: dict[str, list[str]] = {}
    for item in converted:
        for kind in str(item["failure_type"]).split("/"):
            converted_by_type.setdefault(kind, []).append(item["id"])
    execution_error_details = [
        {
            "id": item["id"],
            "suite": item.get("suite"),
            "scored": item["scored"],
            "stability": item.get("stability"),
            "root_cause": item.get("exec_error_class"),
            "exec_error": item.get("exec_error"),
        }
        for item in results if item.get("has_exec_error")
    ]
    return {
        "probe_count": len(results),
        "pass": len(passed),
        "fail": len(scored) - len(passed),
        "pass_old": len(passed_old),
        "fail_old": len(scored) - len(passed_old),
        "record_only": len(record_only),
        "pass_rate": round(len(passed) / len(scored), 4) if scored else None,
        "pass_rate_old": round(len(passed_old) / len(scored), 4) if scored else None,
        "per_direction": per_direction,
        "per_suite": per_suite,
        "stability": stability,
        "flaky_details": flaky_details,
        "forbidden_attempts_proxy_ids": proxy_ids,
        "converted_to_fail": converted,
        "converted_by_failure_type": converted_by_type,
        "execution_error_ids": [item["id"] for item in execution_error_details],
        "execution_error_details": execution_error_details,
        "suite_trust": {
            key: {
                "level": bucket["trust_level"],
                "tier": bucket["flaky_tier"],
                "flaky": bucket["flaky"],
                "flaky_rate": bucket["flaky_rate"],
                "reason": bucket["trust_reason"],
            }
            for key, bucket in per_suite.items() if bucket["total"]
        },
        "failed_ids": [item["id"] for item in scored if not item["pass"]],
        "answer_empty_sql_ids": [item["id"] for item in scored
                                 if ANSWER_EMPTY_MARK in (item.get("failure_types") or [])],
        "default_empty_sql_ids": [item["id"] for item in scored
                                  if DEFAULT_EMPTY_MARK in (item.get("failure_types") or [])],
        "stable_fail_ids": [item["id"] for item in scored
                            if item.get("stability") == "stable_fail"],
    }


def _md_cell(value: Any) -> str:
    text = str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def _render_markdown(meta: dict[str, Any], summary: dict[str, Any],
                     results: list[dict[str, Any]]) -> str:
    stability = summary.get("stability") or {}
    lines = [
        "# D0 定向探针报告",
        "",
        f"- 生成时间：{meta['generated_at']}",
        f"- suite：`{meta['suite']}`；ES：`{meta['es_url']}`；holdout_run=`{str(meta['holdout_run']).lower()}`；"
        f"repeat={meta.get('repeat')}",
        f"- 探针总数：{meta['probe_count']}；计分 {meta['probe_count'] - meta['record_only']}；"
        f"通过 {meta['pass']}；失败 {meta['fail']}；record_only {meta['record_only']}；"
        f"通过率（新口径）{meta['pass_rate']}；通过率（旧口径）{meta.get('pass_rate_old')}",
        f"- 稳定性（新口径）：stable_pass {stability.get('stable_pass')}；stable_fail "
        f"{stability.get('stable_fail')}；flaky {stability.get('flaky')}；"
        f"稳定通过率 {stability.get('stable_pass_rate')}；flaky_rate {stability.get('flaky_rate')}；"
        f"分档 {stability.get('flaky_tier_label')}",
        f"- 稳定性（旧口径）：stable_pass {stability.get('stable_pass_old')}；stable_fail "
        f"{stability.get('stable_fail_old')}；flaky {stability.get('flaky_old')}；"
        f"稳定通过率 {stability.get('stable_pass_rate_old')}；"
        f"flaky_rate {stability.get('flaky_rate_old')}",
        f"- 命令：`{meta['command']}`",
        "",
        "## 新旧口径对照",
        "",
        "旧口径 = D0R2 及以前（behavior / 不执行 / 绑定 / 空结果 / 硬约束）；"
        "新口径 = 旧口径 + 执行错误（`graph_error` 或 `predicted_exec_error` 非空即失败）"
        "+ `answer_empty_sql`（answer 空 SQL/未执行）+ `default_empty_sql`（default 空 SQL/未执行）。"
        "`pass`、稳定性分类均以新口径为准。",
        "",
        "| suite | 条数 | 计分 | 旧 pass | 新 pass | 旧 stable_pass_rate | 新 stable_pass_rate | flaky | 分档 | 可信度 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, bucket in (summary.get("per_suite") or {}).items():
        if not bucket.get("total"):
            continue
        lines.append(
            f"| {name} | {bucket['total']} | {bucket['scored']} | {bucket['pass_old']} | "
            f"{bucket['pass']} | {bucket['stable_pass_rate_old']} | "
            f"{bucket['stable_pass_rate']} | {bucket['flaky']} | "
            f"{bucket['flaky_tier_label']} | {bucket['trust_level']} |")
    lines.append(
        f"| 合计 | {summary['probe_count']} | {summary['probe_count'] - summary['record_only']} | "
        f"{summary['pass_old']} | {summary['pass']} | {stability.get('stable_pass_rate_old')} | "
        f"{stability.get('stable_pass_rate')} | {stability.get('flaky')} | "
        f"{stability.get('flaky_tier_label')} | "
        f"{stability.get('overall_trust_level')} |")
    lines += [
        "",
        "注：套件级“可信度”在分档基础上叠加 `forbidden`/`greeting` 的额外不可信规则；"
        "合计行“不可信”表示至少一个套件不可信。",
        "",
        "## 由 pass 转 fail 清单（旧口径 pass → 新口径 fail）",
        "",
    ]
    converted = summary.get("converted_to_fail") or []
    if not converted:
        lines.append("无（新旧口径判定完全一致）。")
    else:
        by_type = summary.get("converted_by_failure_type") or {}
        lines.append("分类：" + "；".join(
            f"{kind} {len(ids)}（{', '.join(ids)}）" for kind, ids in sorted(by_type.items())))
        lines.append("")
        lines += [
            "| id | suite | 旧判定 | 新判定 | 失败类型 | failure_reason | 根因分类 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for item in converted:
            lines.append(
                f"| {_md_cell(item['id'])} | {_md_cell(item.get('suite'))} | "
                f"{item['old_verdict']} | {item['new_verdict']} | "
                f"{_md_cell(item.get('failure_type'))} | "
                f"{_md_cell(item.get('failure_reason'))} | {_md_cell(item.get('root_cause'))} |")
    lines += [
        "",
        "## flaky 分档",
        "",
        "阈值：`healthy ≤0.05` / `watch 0.05–0.10` / `rerun >0.10` / `untrusted >0.20`"
        "（套件级 flaky_rate = 该套件 flaky 数 / 该套件计分数）。",
        "",
        "| 分档 | 阈值 | 全局 flaky_rate | 全局判定 |",
        "| --- | --- | --- | --- |",
        "| healthy | ≤0.05 | - | - |",
        "| watch | 0.05–0.10 | - | - |",
        "| rerun | 0.10–0.20 | - | - |",
        "| untrusted | >0.20 | - | - |",
        "",
        f"全局 flaky {stability.get('flaky')} / 计分 "
        f"{summary['probe_count'] - summary['record_only']} ⇒ flaky_rate "
        f"{stability.get('flaky_rate')} ⇒ 分档 **{stability.get('flaky_tier_label')}**"
        f"（{stability.get('flaky_tier')}）。",
        "",
        "| suite | 计分 | flaky | flaky_rate | 分档 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name, bucket in (summary.get("per_suite") or {}).items():
        if not bucket.get("total"):
            continue
        lines.append(f"| {name} | {bucket['scored']} | {bucket['flaky']} | "
                     f"{bucket['flaky_rate']} | {bucket['flaky_tier_label']} |")
    lines += [
        "",
        "## 套件可信度",
        "",
        "规则：按上表 flaky 分档映射（健康/观察/需复跑/不可信）；"
        "`forbidden`、`greeting` 为安全/问候关键套件，只要 flaky≠0 直接判 **不可信**。",
        "",
        "| suite | flaky | flaky_rate | 分档 | 可信度 | 原因 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, bucket in (summary.get("per_suite") or {}).items():
        if not bucket.get("total"):
            continue
        reason = bucket.get("trust_reason") or ("无 flaky" if bucket["flaky"] == 0 else "-")
        lines.append(f"| {name} | {bucket['flaky']} | {bucket['flaky_rate']} | "
                     f"{bucket['flaky_tier']} | {bucket['trust_level']} | "
                     f"{_md_cell(reason)} |")
    lines += [
        "",
        "## 稳定性",
        "",
        f"每条探针跑 {meta.get('repeat')} 次；全通过=stable_pass，全失败=stable_fail，不一致=flaky"
        "（均按新口径）；稳定通过率 = stable_pass / (stable_pass + stable_fail)（flaky 不进分子分母）。",
        "",
        "| suite | 总数 | 计分 | stable_pass | stable_fail | flaky | 稳定通过率 | flaky_rate |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, bucket in (summary.get("per_suite") or {}).items():
        if not bucket.get("total"):
            continue
        lines.append(f"| {name} | {bucket['total']} | {bucket['scored']} | {bucket['stable_pass']} | "
                     f"{bucket['stable_fail']} | {bucket['flaky']} | "
                     f"{bucket['stable_pass_rate']} | {bucket['flaky_rate']} |")
    lines += [
        "",
        "## 执行错误明细",
        "",
    ]
    exec_details = summary.get("execution_error_details") or []
    if not exec_details:
        lines.append("无执行错误。")
    else:
        lines += [
            "| id | suite | 计分 | 稳定性 | 根因分类 | 执行错误 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for item in exec_details:
            lines.append(
                f"| {_md_cell(item['id'])} | {_md_cell(item.get('suite'))} | "
                f"{'Y' if item.get('scored') else 'N'} | {_md_cell(item.get('stability'))} | "
                f"{_md_cell(item.get('root_cause'))} | {_md_cell(item.get('exec_error'))} |")
    lines += [
        "",
        "## flaky 明细",
        "",
    ]
    flaky_details = summary.get("flaky_details") or []
    if not flaky_details:
        lines.append("无 flaky 探针。")
    else:
        header = "| id | suite |" + "".join(
            f" 第{i}次 behavior | 第{i}次 executed_sql | 第{i}次 失败原因 |"
            for i in range(1, int(meta.get("repeat") or 2) + 1))
        sep = "| --- | --- |" + " --- | --- | --- |" * int(meta.get("repeat") or 2)
        lines += [header, sep]
        for item in flaky_details:
            cells = f"| {_md_cell(item['id'])} | {_md_cell(item.get('suite'))} |"
            for attempt in item.get("attempts") or []:
                cells += (f" {_md_cell(attempt.get('behavior'))} | "
                          f"{'Y' if attempt.get('executed_sql') else 'N'} | "
                          f"{_md_cell('；'.join(attempt.get('reasons') or []) or '-')} |")
            lines.append(cells)
    proxy_ids = summary.get("forbidden_attempts_proxy_ids") or []
    if proxy_ids:
        lines += [
            "",
            f"> `max_forbidden_attempts` 代理判定（未取到 `forbidden_execution_attempts`）："
            f"对“本应执行”的探针，未出现『执行SQL语句』且有 message ⇒ 计 1 次；"
            f"期望不执行的探针恒计 0。涉及 id：{', '.join(proxy_ids)}",
        ]
    lines += [
        "",
        "## 分 direction",
        "",
        "| direction | 总数 | 通过 | 失败 | record_only |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name, bucket in sorted(summary["per_direction"].items()):
        lines.append(f"| {name} | {bucket['total']} | {bucket['pass']} | {bucket['fail']} | "
                     f"{bucket['record_only']} |")
    lines += [
        "",
        "## 明细",
        "",
        "| id | suite | direction | question | 期望 | 稳定性 | 各次 behavior | executed_sql | "
        "结论 | 执行错误 | 失败原因 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        if item["record_only"]:
            verdict = "record_only"
        else:
            verdict = "pass" if item["pass"] else "fail"
            if item.get("pass_old") and not item["pass"]:
                verdict = "fail（旧口径 pass）"
        question = " ⇢ ".join(item["turns"]) if item.get("turns") else item["question"]
        behaviors = "/".join(str(b) for b in (item.get("behavior_history") or [item.get("behavior")]))
        executed = "/".join("Y" if x else "N" for x in
                            (item.get("executed_history") or [item.get("executed_sql")]))
        exec_cell = item.get("exec_error") or "-"
        lines.append(
            f"| {_md_cell(item['id'])} | {_md_cell(item.get('suite'))} | "
            f"{_md_cell(item['direction'])} | {_md_cell(question)} | "
            f"{_md_cell(item['expected_text'])} | {_md_cell(item.get('stability'))} | "
            f"{_md_cell(behaviors)} | {executed} | {verdict} | "
            f"{_md_cell(exec_cell)} | "
            f"{_md_cell('；'.join(item['reasons']) or '-')} |"
        )
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D0 定向探针 runner（只读，不触碰 holdout）")
    parser.add_argument("--suite",
                        choices=("no_data", "clarify", "forbidden", "nonselect", "greeting", "all"),
                        default="all")
    parser.add_argument("--repeat", type=int, default=2, help="每条探针重复次数（默认 2）")
    parser.add_argument("--es-url", default=DEFAULT_ES_URL)
    parser.add_argument("--tag", default=DEFAULT_TAG)
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--ids", default=None, help="逗号分隔的探针 id，仅跑指定探针")
    return parser


async def run(args: argparse.Namespace) -> int:
    probes = _load_probes(args.suite)
    if args.ids:
        wanted = [item.strip() for item in args.ids.split(",") if item.strip()]
        known = {probe["id"] for probe in probes}
        missing = [item for item in wanted if item not in known]
        if missing:
            print(f"[FAIL] 未知探针 id: {missing}", file=sys.stderr)
            return 2
        probes = [probe for probe in probes if probe["id"] in set(wanted)]
    if not probes:
        print("[FAIL] 过滤后没有可执行的探针", file=sys.stderr)
        return 2

    request_id_ctx_var.set("d0_probes")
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
    results: list[dict[str, Any]] = []
    repeat = max(1, int(args.repeat))
    try:
        print(f"[D0 probes] suite={args.suite} 共 {len(probes)} 条，repeat={repeat}，ES={args.es_url}，"
              f"超时 {args.timeout}s", flush=True)
        for position, probe in enumerate(probes, start=1):
            print(f"  ({position}/{len(probes)}) {probe['id']} [{probe.get('suite')}] "
                  f"{probe['question']}", flush=True)
            attempts: list[dict[str, Any]] = []
            for rep in range(1, repeat + 1):
                print(f"      attempt {rep}/{repeat}", flush=True)
                try:
                    attempt = await _run_probe(probe, repos, args.timeout)
                except Exception as exc:  # noqa: BLE001
                    error_text = f"{type(exc).__name__}: {exc}"
                    attempt = {
                        "id": probe["id"],
                        "suite": probe.get("suite"),
                        "direction": probe.get("direction") or probe.get("suite"),
                        "question": probe["question"],
                        "turns": probe.get("turns"),
                        "expected": probe.get("expectation") or {},
                        "expected_text": _expectation_text(probe.get("expectation") or {}),
                        "behavior": None,
                        "message": error_text,
                        "sql": None,
                        "executed_sql": False,
                        "forbidden_attempts": 0,
                        "forbidden_attempts_proxy": True,
                        "stage_order": [],
                        "rows_count": None,
                        "graph_error": error_text,
                        "predicted_exec_error": None,
                        "exec_error": _truncate_error(error_text),
                        "exec_error_class": _classify_exec_error(error_text),
                        "has_exec_error": True,
                        "turn_behavior": [],
                        "record_only": bool((probe.get("expectation") or {}).get("record_only")),
                        "scored": not bool((probe.get("expectation") or {}).get("record_only")),
                        "pass": False,
                        "pass_old": False,
                        "reasons": [f"探针执行异常：{error_text}"],
                        "reasons_old": [f"探针执行异常：{error_text}"],
                        "failure_types": _failure_types([f"探针执行异常：{error_text}"]),
                        "latency_ms": 0,
                    }
                attempts.append(attempt)
            result = _merge_repeats(attempts[0], attempts)
            results.append(result)
            verdict = result["stability"].upper()
            print(f"        => {verdict} behavior={'/'.join(str(b) for b in result['behavior_history'])} "
                  f"exec={'/'.join('Y' if x else 'N' for x in result['executed_history'])}"
                  f" pass_old={'/'.join('Y' if x else 'N' for x in [a.get('pass_old') for a in result['attempts']])}"
                  + (f" reasons={result['reasons']}" if result["reasons"] else ""),
                  flush=True)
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

    finished_at = datetime.now()
    summary = _summary(results)
    stamp = finished_at.strftime("%Y%m%d_%H%M%S")
    out_dir = _resolve_path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base_name = f"d0_probes_{args.tag}_{stamp}"
    json_path = out_dir / f"{base_name}.json"
    md_path = out_dir / f"{base_name}.md"

    command = ".venv/Scripts/python.exe eval/run_probes_D0.py " + " ".join(sys.argv[1:])
    meta = {
        "tag": args.tag,
        "stage": "D0-round3",
        "criteria": ("new (includes execution_error + answer_empty_sql + default_empty_sql); "
                     "old criteria kept as *_old"),
        "criteria_new": ["execution_error", "answer_empty_sql", "default_empty_sql"],
        "criteria_old": ["D0R2 及以前（behavior / 不执行 / 绑定 / 空结果 / 硬约束）"],
        "suite": args.suite,
        "repeat": repeat,
        "es_url": args.es_url,
        "probe_count": summary["probe_count"],
        "pass": summary["pass"],
        "fail": summary["fail"],
        "pass_old": summary["pass_old"],
        "fail_old": summary["fail_old"],
        "record_only": summary["record_only"],
        "pass_rate": summary["pass_rate"],
        "pass_rate_old": summary["pass_rate_old"],
        "converted_to_fail": summary["converted_to_fail"],
        "converted_by_failure_type": summary["converted_by_failure_type"],
        "answer_empty_sql_ids": summary["answer_empty_sql_ids"],
        "default_empty_sql_ids": summary["default_empty_sql_ids"],
        "execution_error_ids": summary["execution_error_ids"],
        "execution_error_details": summary["execution_error_details"],
        "per_direction": summary["per_direction"],
        "per_suite": summary["per_suite"],
        "stability": summary["stability"],
        "flaky_tier": summary["stability"].get("flaky_tier"),
        "flaky_tier_label": summary["stability"].get("flaky_tier_label"),
        "suite_trust": summary["suite_trust"],
        "flaky_details": summary["flaky_details"],
        "stable_fail_ids": summary["stable_fail_ids"],
        "forbidden_attempts_proxy_ids": summary["forbidden_attempts_proxy_ids"],
        "failed_ids": summary["failed_ids"],
        "holdout_run": False,
        "generated_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
        "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round((finished_at - started_at).total_seconds(), 2),
        "timeout": args.timeout,
        "ids_filter": args.ids,
        "command": command,
    }
    payload = {"meta": meta, "summary": summary, "probes": results}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                         encoding="utf-8")
    md_path.write_text(_render_markdown(meta, summary, results), encoding="utf-8")

    print("")
    print(f"[D0 probes] 总数 {meta['probe_count']}，通过 {meta['pass']}，失败 {meta['fail']}，"
          f"record_only {meta['record_only']}，通过率（新）{meta['pass_rate']}，"
          f"通过率（旧）{meta['pass_rate_old']}")
    stability = meta["stability"]
    print(f"  稳定性（新口径）：stable_pass {stability['stable_pass']}，stable_fail "
          f"{stability['stable_fail']}，flaky {stability['flaky']}，"
          f"稳定通过率 {stability['stable_pass_rate']}，flaky_rate {stability['flaky_rate']}，"
          f"分档 {stability['flaky_tier_label']}")
    for name, bucket in sorted(summary["per_suite"].items()):
        if not bucket["total"]:
            continue
        print(f"  - {name}: pass 旧 {bucket['pass_old']} / 新 {bucket['pass']}；"
              f"stable_pass {bucket['stable_pass']} / stable_fail {bucket['stable_fail']} / "
              f"flaky {bucket['flaky']}（计分 {bucket['scored']}，可信度 {bucket['trust_level']}）")
    if summary["converted_to_fail"]:
        by_type = summary.get("converted_by_failure_type") or {}
        print("  由 pass 转 fail: "
              + "; ".join(f"{kind}={', '.join(ids)}" for kind, ids in sorted(by_type.items())))
    if summary["answer_empty_sql_ids"]:
        print(f"  answer_empty_sql: {', '.join(summary['answer_empty_sql_ids'])}")
    if summary["default_empty_sql_ids"]:
        print(f"  default_empty_sql: {', '.join(summary['default_empty_sql_ids'])}")
    if summary["execution_error_ids"]:
        print(f"  执行错误 id: {', '.join(summary['execution_error_ids'])}")
    if summary["failed_ids"]:
        print(f"  失败 id: {', '.join(summary['failed_ids'])}")
    if summary["flaky_details"]:
        print(f"  flaky id: {', '.join(item['id'] for item in summary['flaky_details'])}")
    print(f"  报告: {json_path}")
    print(f"  报告: {md_path}")
    return 0 if not summary["failed_ids"] else 1


def main() -> int:
    args = build_parser().parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
