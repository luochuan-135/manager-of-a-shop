"""C 阶段评测口径常量与结果等价工具。

用法（在 data-agent 目录下）：
    from eval.c_schema import CASE_TYPES, BEHAVIORS, FAILURE_TYPES
    from eval.c_schema import canonical_temporal, equivalent_temporal, equivalent_rows

口径见 `eval/C_ANNOTATION_SPEC.md`：
1. 严格 EA：行数/列数一致 + 数值容差 0.01 + 字符串精确（去首尾空格）。
2. 语义 EA：仅对 `date_format_equivalence=true` 的题启用，按固定白名单比较月份/日期表示。
3. 语义 EA 不得放宽维度值、度量值、行数或列数。
"""

from __future__ import annotations

import datetime as _dt
import re
from collections import Counter
from decimal import Decimal
from typing import Any, Mapping, Sequence

CASE_TYPES = ("standard", "vague", "ambiguous_column", "no_value", "multi_turn")

BEHAVIORS = ("answer", "clarify", "default", "correct_column", "no_data")

FAILURE_TYPES = (
    "execution_error",
    "syntax_error",
    "schema_linking",
    "value_recall_noise",
    "guard_false_positive",
    "output_column",
    "grouping_granularity",
    "tie_breaker",
    "date_format",
    "ambiguity_clarification",
    "no_data_handling",
    "multi_turn_context",
    "other",
)

# 判定优先级（从高到低，命中即停）
FAILURE_PRIORITY = (
    "syntax_error",
    "execution_error",
    "schema_linking",
    "guard_false_positive",
    "value_recall_noise",
    "ambiguity_clarification",
    "no_data_handling",
    "multi_turn_context",
    "output_column",
    "grouping_granularity",
    "date_format",
    "tie_breaker",
    "other",
)

_NUMERIC_TOLERANCE = 0.01


# ---------------------------------------------------------------------------
# 时间表示白名单
# ---------------------------------------------------------------------------
_SEP_RE = re.compile(r"[年月/\-.]")
_DATE_YMD_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_DATE_YYYYMMDD_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_DATE_MD_RE = re.compile(r"^(\d{1,2})-(\d{1,2})$")
_MONTH_YM_RE = re.compile(r"^(\d{4})-(\d{1,2})$")
_MONTH_YYYYMM_RE = re.compile(r"^(\d{4})(\d{2})$")
_MONTH_RE = re.compile(r"^(\d{1,2})$")


def _normalize_temporal_text(value: str) -> str:
    text = value.strip()
    if not text:
        return text
    text = text.replace("年", "-").replace("月", "-").replace("日", "")
    text = text.replace("/", "-").replace(".", "-")
    text = re.sub(r"-+", "-", text)
    return text.strip("-")


def canonical_temporal(value: Any) -> tuple[str, int | None, int, int | None] | None:
    """把白名单内的月份/日期表示归一化为 (kind, year, month, day)。

    kind: "month" 或 "date"；无年份时 year 为 None。
    非白名单值返回 None。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, _dt.datetime):
        return ("date", value.year, value.month, value.day)
    if isinstance(value, _dt.date):
        return ("date", value.year, value.month, value.day)

    if isinstance(value, int):
        if 1 <= value <= 12:
            return ("month", None, value, None)
        text = str(value)
    elif isinstance(value, str):
        text = value
    else:
        return None

    text = text.strip()
    if not text:
        return None

    normalized = _normalize_temporal_text(text)

    m = _DATE_YMD_RE.match(normalized)
    if m:
        year, month, day = (int(g) for g in m.groups())
        if _valid_date(year, month, day):
            return ("date", year, month, day)
        return None

    m = _DATE_YYYYMMDD_RE.match(normalized)
    if m:
        year, month, day = (int(g) for g in m.groups())
        if _valid_date(year, month, day):
            return ("date", year, month, day)
        return None

    m = _DATE_MD_RE.match(normalized)
    if m:
        month, day = (int(g) for g in m.groups())
        if _valid_date(2025, month, day):
            return ("date", None, month, day)
        return None

    m = _MONTH_YM_RE.match(normalized)
    if m:
        year, month = (int(g) for g in m.groups())
        if 1 <= month <= 12:
            return ("month", year, month, None)
        return None

    m = _MONTH_YYYYMM_RE.match(normalized)
    if m:
        year, month = (int(g) for g in m.groups())
        if 1 <= month <= 12:
            return ("month", year, month, None)
        return None

    m = _MONTH_RE.match(normalized)
    if m:
        month = int(m.group(1))
        if 1 <= month <= 12:
            return ("month", None, month, None)
        return None

    return None


def _valid_date(year: int, month: int, day: int) -> bool:
    try:
        _dt.date(year, month, day)
    except ValueError:
        return False
    return True


def equivalent_temporal(a: Any, b: Any) -> tuple[bool, str]:
    """按白名单判断两个时间表示是否等价，返回 (是否等价, 原因)。"""
    ca = canonical_temporal(a)
    cb = canonical_temporal(b)
    if ca is None or cb is None:
        return False, "非白名单内的月份/日期值"
    if ca[0] != cb[0]:
        return False, f"时间粒度不同：{ca[0]} vs {cb[0]}"

    kind, year_a, month_a, day_a = ca
    _, year_b, month_b, day_b = cb

    if year_a is not None and year_b is not None and year_a != year_b:
        return False, f"年份不同：{year_a} vs {year_b}"
    if month_a != month_b:
        return False, f"月份不同：{month_a} vs {month_b}"
    if kind == "date" and day_a != day_b:
        return False, f"日期不同：{day_a} vs {day_b}"
    if year_a is None or year_b is None:
        return True, "一侧无年份，仅按月份/日期比较等价"
    return True, "同一年月/日期"


# ---------------------------------------------------------------------------
# 结果集比较
# ---------------------------------------------------------------------------
def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _normalize_cell(value: Any) -> Any:
    if isinstance(value, Decimal):
        return round(float(value), 2)
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, str):
        return value.strip()
    return value


def _cell_equal(left: Any, right: Any) -> bool:
    left_n = _normalize_cell(left)
    right_n = _normalize_cell(right)
    if _is_number(left_n) and _is_number(right_n):
        return abs(float(left_n) - float(right_n)) <= _NUMERIC_TOLERANCE
    return left_n == right_n


def _row_values(row: Any) -> list:
    if isinstance(row, Mapping):
        return [_normalize_cell(v) for v in row.values()]
    if isinstance(row, Sequence) and not isinstance(row, (str, bytes, bytearray)):
        return [_normalize_cell(v) for v in row]
    raise TypeError(f"无法识别的结果行类型: {type(row)!r}")


def _sort_key(value: Any) -> tuple:
    if isinstance(value, bool):
        return (3, int(value), "")
    if _is_number(value):
        return (0, float(value), "")
    if isinstance(value, str):
        return (1, 0.0, value)
    if value is None:
        return (2, 0.0, "")
    return (4, 0.0, repr(value))


def _row_key(values: list) -> tuple:
    return tuple(sorted(values, key=_sort_key))


def _multiset_equal(gold_rows: list[list], pred_rows: list[list]) -> bool:
    gold_keys = Counter(_row_key(r) for r in gold_rows)
    pred_keys = Counter(_row_key(r) for r in pred_rows)
    if gold_keys == pred_keys:
        return True

    used = [False] * len(pred_rows)
    for gold_row in gold_rows:
        matched = False
        gold_sorted = _row_key(gold_row)
        for idx, pred_row in enumerate(pred_rows):
            if used[idx] or len(gold_sorted) != len(pred_row):
                continue
            if all(_cell_equal(a, b) for a, b in zip(gold_sorted, _row_key(pred_row))):
                used[idx] = True
                matched = True
                break
        if not matched:
            return False
    return True


def _perfect_match(left: list, right: list, equals) -> bool:
    """二分图完美匹配（小规模 DFS 增广路）。"""
    n = len(left)
    if n != len(right):
        return False
    if n == 0:
        return True
    adjacency = [[j for j, b in enumerate(right) if equals(a, b)] for a in left]
    match_right = [-1] * n

    def augment(i: int, seen: list[bool]) -> bool:
        for j in adjacency[i]:
            if seen[j]:
                continue
            seen[j] = True
            if match_right[j] == -1 or augment(match_right[j], seen):
                match_right[j] = i
                return True
        return False

    return all(augment(i, [False] * n) for i in range(n))


def _values_semantic_equal(gold_values: list, pred_values: list, flag: bool) -> bool:
    if len(gold_values) != len(pred_values):
        return False

    def equals(a: Any, b: Any) -> bool:
        if _cell_equal(a, b):
            return True
        if not flag:
            return False
        ok, _ = equivalent_temporal(a, b)
        return ok

    return _perfect_match(gold_values, pred_values, equals)


def equivalent_rows(
    gold_rows: Sequence[Any],
    pred_rows: Sequence[Any],
    date_format_equivalence: bool = False,
) -> bool:
    """比较两个结果集。

    - 行数必须一致；每行列数必须一致；数值容差 0.01；字符串去首尾空格。
    - 默认按严格 EA 比较（列名/列顺序不参与，按行值多重集）。
    - 仅当 `date_format_equivalence=True` 且严格比较失败时，才按月份/日期白名单做语义等价。
    - 语义等价不放宽任何维度值/度量值/行数/列数差异。
    """
    gold_values = [_row_values(row) for row in gold_rows]
    pred_values = [_row_values(row) for row in pred_rows]

    if len(gold_values) != len(pred_values):
        return False
    if any(len(g) != len(p) for g, p in zip(gold_values, pred_values)):
        return False
    # 所有行内列数必须一致（不允许"某几行多一列"）
    column_counts = {len(row) for row in gold_values + pred_values}
    if len(column_counts) > 1:
        return False

    if _multiset_equal(gold_values, pred_values):
        return True
    if not date_format_equivalence:
        return False

    # 语义比较：行级二分图匹配，行内值按白名单配对
    return _perfect_match(
        gold_values,
        pred_values,
        lambda g, p: _values_semantic_equal(g, p, True),
    )
