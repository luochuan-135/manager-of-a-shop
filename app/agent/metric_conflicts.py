"""T13：口径冲突 clarify 种子（由 L16 conflicts.json 派生的运行时配置）。

行为路由在确定性规则阶段优先检查高/中风险口径冲突，命中即触发 clarify，
避免 LLM 在“销售额 vs revenue / 退款 / 软删除”等未裁决口径上自行猜测。
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

CONFLICTS_FILE = Path(__file__).resolve().parents[2] / "conf" / "metric_conflicts.json"


@lru_cache(maxsize=1)
def load_metric_conflicts() -> tuple[dict[str, Any], ...]:
    try:
        raw = json.loads(CONFLICTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    items = raw.get("conflicts") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return ()
    return tuple(item for item in items if isinstance(item, dict) and item.get("id"))


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def detect_metric_conflict_clarify(query: str) -> dict[str, Any] | None:
    """命中口径冲突种子时返回 clarify 结果；按命中词数量选最具体冲突（并列取配置顺序）。"""
    text = _normalize(query)
    if not text:
        return None
    best: tuple[int, dict[str, Any], list[str]] | None = None
    for conflict in load_metric_conflicts():
        terms = [str(term) for term in (conflict.get("clarify_terms") or []) if str(term).strip()]
        matched = [term for term in terms if len(_normalize(term)) >= 2 and _normalize(term) in text]
        if not matched:
            continue
        if best is None or len(matched) > best[0]:
            best = (len(matched), conflict, matched)
    if best is None:
        return None
    _, conflict, matched = best
    question = str(conflict.get("clarify_question") or "请确认该指标的业务口径。")
    return {
        "behavior": "clarify",
        "conflict_id": str(conflict["id"]),
        "conflict_severity": str(conflict.get("severity") or ""),
        "matched_terms": matched,
        "clarify_question": question,
        "message": question,
    }
