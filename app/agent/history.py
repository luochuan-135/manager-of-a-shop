"""T06 多轮会话：历史记录裁剪、followup 判定与跨轮上下文构建（纯函数，无 IO）。

设计约束：
- 历史只保存可序列化的轮次摘要（不保存完整结果行，避免敏感明细进入 checkpointer）；
- 存储前按「最近 N 轮 + 字符预算」裁剪，被裁掉的轮次折叠为 `history_summary`；
- 追问轮（followup）才携带上一轮 sql/table_infos/bound_values 等上下文，独立新问题不继承旧过滤条件。
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.agent.time_context import time_inheritance_directive

MAX_HISTORY_TURNS = 5
MAX_HISTORY_CHARS = 1600
MAX_SUMMARY_CHARS = 300
_SQL_MAX_CHARS = 600
_MSG_MAX_CHARS = 200

# 接力式短问句：很短，或含“那/这/它/呢/再算/换成/这样”等指代与延续词。
_FOLLOWUP_RE = re.compile(r"那|这|它|呢|同样|继续|换成|再来|再算|再看|再按|这样|那样")
# 带显式指代/延续词的追问才继承上一轮结构化上下文（避免很短的全新问题继承旧过滤条件）。
_FOLLOWUP_CUE_RE = re.compile(r"那|这|它|呢|同样|继续|换成|再来|再算|再看|再按|这样|那样|上个月|上月|这个月|本月")


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def is_followup_question(current: str) -> bool:
    """接力式短问句：很短，或含“那/这/它/呢/再算/换成/这样”等指代与延续词。"""
    text = _clean_text(current)
    if not text:
        return False
    return len(text) <= 12 or bool(_FOLLOWUP_RE.search(text))


def is_followup_carry(current: str) -> bool:
    """是否应继承上一轮 sql/table_infos/bound_values/口径（要求显式指代/时间延续词）。"""
    text = _clean_text(current)
    if not text:
        return False
    return bool(_FOLLOWUP_CUE_RE.search(text))


def _truncate(value: Any, limit: int) -> str:
    text = "" if value is None else str(value)
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def make_turn_record(state: Mapping[str, Any]) -> dict:
    """把一轮最终 state 压缩为可持久化的历史记录（不保存结果明细）。"""
    return {
        "query": _truncate(state.get("query"), 200),
        "behavior": str(state.get("behavior") or ""),
        "sql": _truncate(state.get("sql"), _SQL_MAX_CHARS),
        "message": _truncate(state.get("message") or "", _MSG_MAX_CHARS),
        "default_assumption": _truncate(state.get("default_assumption") or "", 160),
        "result_row_count": state.get("result_row_count"),
    }


def _record_size(record: Mapping[str, Any]) -> int:
    return len(json.dumps(dict(record), ensure_ascii=False, default=str))


def trim_history(messages: Sequence[Mapping[str, Any]] | None, *,
                 max_turns: int = MAX_HISTORY_TURNS,
                 max_chars: int = MAX_HISTORY_CHARS) -> tuple[list[dict], str]:
    """保留最近 max_turns 轮且在 max_chars 预算内；更早轮次折叠为 summary。"""
    records = [dict(item) for item in (messages or []) if isinstance(item, Mapping)]
    records = [r for r in records if str(r.get("query") or "").strip() or str(r.get("sql") or "").strip()]
    if not records:
        return [], ""
    window = records[-max_turns:] if len(records) > max_turns else records
    kept_rev: list[dict] = []
    used = 0
    budget = max(80, int(max_chars))
    for record in reversed(window):
        size = _record_size(record)
        if kept_rev and used + size > budget:
            break
        kept_rev.append(record)
        used += size
    kept = list(reversed(kept_rev))
    dropped = records[: len(records) - len(kept)] if len(kept) < len(records) else []
    summary = ""
    if dropped:
        items = [f"{_truncate(rec.get('query') or '-', 24)}({rec.get('behavior') or '-'})" for rec in dropped]
        summary = _truncate(f"更早 {len(dropped)} 轮：" + "；".join(items), MAX_SUMMARY_CHARS)
    return kept, summary


def render_history_block(state: Mapping[str, Any], *, max_chars: int = MAX_HISTORY_CHARS) -> str:
    """把会话历史渲染为可注入 SQL prompt 的紧凑文本块；无历史返回空串。"""
    records = [dict(item) for item in (state.get("messages") or []) if isinstance(item, Mapping)]
    if not records and state.get("previous_query"):
        records = [make_turn_record({
            "query": state.get("previous_query"),
            "behavior": state.get("previous_behavior"),
            "sql": state.get("previous_sql"),
        })]
    if not records:
        return ""

    header = [
        "[对话历史（最近轮次，仅用于理解追问指代；与当前问题冲突时以当前问题为准）]",
    ]
    summary = str(state.get("history_summary") or "").strip()
    if summary:
        header.append(f"摘要：{summary}")
    directive = time_inheritance_directive(state)
    if directive:
        header.append(directive)

    tail: list[str] = []
    prev_assumption = str(state.get("previous_default_assumption") or "").strip()
    if prev_assumption:
        tail.append("上一轮默认口径：" + prev_assumption[:240])
    prev_values = [str(v) for v in (state.get("previous_bound_values") or []) if str(v).strip()]
    if prev_values:
        tail.append("上一轮过滤取值：" + "、".join(prev_values)[:200])
    prev_tables = [
        str(t.get("name")) for t in (state.get("previous_table_infos") or [])
        if isinstance(t, Mapping) and t.get("name")
    ]
    if prev_tables:
        tail.append("上一轮涉及表：" + "、".join(prev_tables)[:200])

    budget = max(200, int(max_chars) - sum(len(line) + 1 for line in header + tail) - 16)
    record_lines_rev: list[str] = []
    used = 0
    for record in reversed(records):
        parts = [f"用户：{_truncate(record.get('query') or '-', 200)}"]
        if record.get("behavior"):
            parts.append(f"行为：{record['behavior']}")
        if record.get("sql"):
            parts.append(f"SQL：{record['sql']}")
        if record.get("message"):
            parts.append(f"回复：{record['message']}")
        if record.get("result_row_count") is not None:
            parts.append(f"结果行数：{record['result_row_count']}")
        line = "；".join(parts)
        if record_lines_rev and used + len(line) + 1 > budget:
            break
        record_lines_rev.append(line)
        used += len(line) + 1
    lines = header + list(reversed(record_lines_rev)) + tail
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max(0, max_chars - 1)] + "…"
    return text


def build_turn_input(query: str, previous_state: Mapping[str, Any] | None = None) -> dict:
    """为新一轮构造完整初始 state：重置轮内字段，携带裁剪后的会话历史。"""
    prev = dict(previous_state or {}) if isinstance(previous_state, Mapping) else {}
    has_prev = bool(prev.get("query") or prev.get("messages") or prev.get("sql"))
    raw_messages = list(prev.get("messages") or [])
    if prev.get("query"):
        last_query = str(raw_messages[-1].get("query") or "") if raw_messages and isinstance(raw_messages[-1], Mapping) else None
        if last_query != str(prev.get("query")):
            raw_messages.append(make_turn_record(prev))
    messages, summary = trim_history(raw_messages)
    followup = bool(has_prev and is_followup_carry(query))
    prev_tables = copy.deepcopy(list(prev.get("table_infos") or []))
    prev_metrics = copy.deepcopy(list(prev.get("metric_infos") or []))
    prev_bound = [str(v) for v in (prev.get("bound_values") or []) if str(v).strip()]

    return {
        # —— 本轮字段全部重置，避免 checkpointer 继承上一轮执行态 ——
        "query": query,
        "keywords": [],
        "retrieved_metrics": [],
        "retrieved_columns": [],
        "retrieved_values": [],
        "table_infos": [],
        "metric_infos": [],
        "date_info": {},
        "db_info": {},
        "sql": "",
        "error": None,
        "behavior": None,
        "message": None,
        "no_data_reason": None,
        "clarify_question": None,
        "default_assumption": None,
        "behavior_context": None,
        "value_probe": None,
        "intercept_reason": None,
        "behavior_raw": None,
        "entity_candidates": [],
        "bound_values": list(prev_bound) if followup else [],
        "value_combo_empty": False,
        "probe_error": None,
        "value_binding_missing": [],
        "value_binding_repaired": False,
        "value_binding_rejected": None,
        "correction_attempts": 0,
        "correction_history": [],
        "forbidden_execution_attempts": 0,
        "forbidden_execution_reason": None,
        "output_guard_blocked": False,
        "output_guard_blocked_reason": None,
        "output_guard_retries": 0,
        "output_guard_retry_done": False,
        "sql_guard_violations": [],
        "sql_guard_repaired": False,
        "sql_guard_remaining": [],
        "sql_guard_repair_rejected": None,
        "result_row_count": None,
        "result_columns": [],
        "result_truncated": False,
        # —— 跨轮会话字段 ——
        "messages": messages,
        "history_summary": summary,
        "turn_count": (int(prev.get("turn_count") or 0) + 1) if has_prev else 1,
        "previous_query": str(prev.get("query") or ""),
        "previous_sql": str(prev.get("sql") or ""),
        "previous_behavior": str(prev.get("behavior") or ""),
        "previous_bound_values": prev_bound,
        "previous_table_infos": prev_tables,
        "previous_metric_infos": prev_metrics,
        "previous_default_assumption": str(prev.get("default_assumption") or ""),
        "followup_carry": followup,
    }
