"""T08/Stage1：多轮时间继承规则（纯函数，无 IO）。

规则（写死不漂移）：
1. 字段来源：当前问题文本、上一轮 SQL、上一轮问题文本、历史 messages（新→旧）、
   上一轮/当前 default_assumption。
2. 优先级：当前问题显式时间 > 上一轮 SQL 的 date_id 过滤 > 上一轮问题显式时间 >
   最近一条含时间的历史记录 > default_assumption。
3. 缺失回填：仅当 followup_carry=True 且当前问题没有显式时间时，按上述顺序继承最近一轮时间范围；
   非 followup 或当前无历史时不回填。
4. 冲突处理：当前问题显式时间优先，此时不注入上一轮时间（例如“那 2025 年 2 月呢？”）。
5. 时区与粒度：业务日期列 date_id 为 YYYYMMDD 整数（dim_date 业务日期，Asia/Shanghai），
   不做时区换算；仅支持带 4 位年份的绝对月份/季度/年份/日期段；
   无年份或相对时间（如“上个月”）不猜测、不编造年份。
6. 父子记录：以 state.previous_sql / previous_query 为直接父记录；若上一轮无 SQL（如 clarify），
   回退扫描 messages 中最近一条带时间的信息。
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping
from dataclasses import dataclass

TIMEZONE = "Asia/Shanghai"

_SOURCE_CURRENT = "current_query"
_SOURCE_PREV_SQL = "previous_sql"
_SOURCE_PREV_QUERY = "previous_query"
_SOURCE_MESSAGES = "messages"
_SOURCE_DEFAULT = "default_assumption"
_SOURCE_NONE = "none"
_INHERITED_SOURCES = frozenset({_SOURCE_PREV_SQL, _SOURCE_PREV_QUERY, _SOURCE_MESSAGES, _SOURCE_DEFAULT})

_CN_MONTH = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
    "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12,
}
_CN_QUARTER = {"一": 1, "二": 2, "三": 3, "四": 4}

_RANGE_RE = re.compile(
    r"(?P<y1>\d{4})\s*年\s*(?P<m1>\d{1,2})\s*月\s*(?P<d1>\d{1,2})\s*日?\s*"
    r"(?:至|到|~|～|-|—|－)\s*"
    r"(?:(?P<y2>\d{4})\s*年\s*)?(?P<m2>\d{1,2})\s*月\s*(?P<d2>\d{1,2})\s*日?"
)
_QUARTER_RE = re.compile(
    r"(?P<y>\d{4})\s*年\s*(?:第\s*)?(?P<q>[一二三四1-4])\s*季度|"
    r"(?P<y2>\d{4})\s*年\s*Q(?P<q2>[1-4])|"
    r"(?P<y3>\d{4})\s*Q(?P<q3>[1-4])",
    re.I,
)
_MONTH_RE = re.compile(
    r"(?P<y>\d{4})\s*年\s*(?P<m>\d{1,2})\s*月(?!\s*\d)|"
    r"(?P<y2>\d{4})\s*年\s*(?P<mcn>十[一二]?|[一二三四五六七八九])\s*月|"
    r"(?P<y3>\d{4})[-/](?P<m2>\d{1,2})(?![-/]\d)"
)
_YEAR_RE = re.compile(r"(?P<y>\d{4})\s*年")
_ASSUMPTION_RANGE_RE = re.compile(
    r"时间\s*=\s*(?P<y1>\d{4})-(?P<m1>\d{2})-(?P<d1>\d{2})\s*(?:~|～|至|到|-)\s*"
    r"(?P<y2>\d{4})-(?P<m2>\d{2})-(?P<d2>\d{2})"
)
_SQL_BETWEEN_RE = re.compile(
    r"(?is)(?:`?\w+`?\s*\.\s*)?`?date_id`?\s+between\s+(\d{8})\s+and\s+(\d{8})"
)
_SQL_GE_LE_RE = re.compile(
    r"(?is)(?:`?\w+`?\s*\.\s*)?`?date_id`?\s*>=\s*(\d{8}).*?"
    r"(?:`?\w+`?\s*\.\s*)?`?date_id`?\s*<=\s*(\d{8})"
)


@dataclass(frozen=True)
class TimeScope:
    start: int | None
    end: int | None
    source: str
    raw: str = ""
    timezone: str = TIMEZONE

    @property
    def inherited(self) -> bool:
        return self.source in _INHERITED_SOURCES

    @property
    def has_range(self) -> bool:
        return self.start is not None and self.end is not None

    def human(self) -> str:
        if not self.has_range:
            return ""
        return f"{_yyyymmdd(self.start)} 至 {_yyyymmdd(self.end)}"


def _yyyymmdd(value: int) -> str:
    text = str(value)
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}"


def _month_range(year: int, month: int) -> tuple[int, int]:
    if not (1 <= month <= 12):
        raise ValueError(f"invalid month: {month}")
    last_day = calendar.monthrange(year, month)[1]
    return year * 10000 + month * 100 + 1, year * 10000 + month * 100 + last_day


def _quarter_range(year: int, quarter: int) -> tuple[int, int]:
    if not (1 <= quarter <= 4):
        raise ValueError(f"invalid quarter: {quarter}")
    start_month = 3 * (quarter - 1) + 1
    end_month = start_month + 2
    start, _ = _month_range(year, start_month)
    _, end = _month_range(year, end_month)
    return start, end


def _year_range(year: int) -> tuple[int, int]:
    return year * 10000 + 101, year * 10000 + 1231


def extract_time_scope_from_text(text: str) -> tuple[int, int] | None:
    """从自然语言问题中抽取带 4 位年份的绝对时间范围（区间 > 季度 > 月 > 年）。"""
    raw = str(text or "")
    match = _RANGE_RE.search(raw)
    if match:
        y1, m1, d1 = int(match.group("y1")), int(match.group("m1")), int(match.group("d1"))
        y2 = int(match.group("y2")) if match.group("y2") else y1
        m2, d2 = int(match.group("m2")), int(match.group("d2"))
        try:
            start = y1 * 10000 + m1 * 100 + d1
            end = y2 * 10000 + m2 * 100 + d2
        except Exception:  # noqa: BLE001
            start = end = 0
        if 19000101 <= start <= end <= 29991231:
            return start, end
    match = _QUARTER_RE.search(raw)
    if match:
        y = int(match.group("y") or match.group("y2") or match.group("y3"))
        q_raw = match.group("q") or match.group("q2") or match.group("q3")
        q = _CN_QUARTER.get(q_raw) or int(q_raw)
        return _quarter_range(y, q)
    match = _MONTH_RE.search(raw)
    if match:
        y = int(match.group("y") or match.group("y2") or match.group("y3"))
        if match.group("m") or match.group("m2"):
            m = int(match.group("m") or match.group("m2"))
        else:
            m = _CN_MONTH.get(match.group("mcn") or "", 0)
        if m:
            return _month_range(y, m)
    match = _YEAR_RE.search(raw)
    if match:
        return _year_range(int(match.group("y")))
    return None


def extract_time_scope_from_sql(sql: str) -> tuple[int, int] | None:
    """从 SQL 的 date_id 过滤中抽取时间范围（BETWEEN 或 >=/<=）。"""
    raw = str(sql or "")
    match = _SQL_BETWEEN_RE.search(raw) or _SQL_GE_LE_RE.search(raw)
    if not match:
        return None
    try:
        start, end = int(match.group(1)), int(match.group(2))
    except (TypeError, ValueError):
        return None
    if 19000101 <= start <= end <= 29991231:
        return start, end
    return None


def extract_time_scope_from_assumption(text: str) -> tuple[int, int] | None:
    match = _ASSUMPTION_RANGE_RE.search(str(text or ""))
    if not match:
        return None
    start = int(match.group("y1")) * 10000 + int(match.group("m1")) * 100 + int(match.group("d1"))
    end = int(match.group("y2")) * 10000 + int(match.group("m2")) * 100 + int(match.group("d2"))
    if 19000101 <= start <= end <= 29991231:
        return start, end
    return None


def _scope(start_end: tuple[int, int] | None, source: str, raw: str = "") -> TimeScope:
    if not start_end:
        return TimeScope(None, None, _SOURCE_NONE)
    return TimeScope(start_end[0], start_end[1], source, raw[:160])


def resolve_time_scope(state: Mapping | None, current_query: str | None = None) -> TimeScope:
    """按优先级解析本轮时间范围；返回 source 与 inherited 标记。"""
    state = state or {}
    query = str(current_query if current_query is not None else state.get("query") or "")
    current = extract_time_scope_from_text(query)
    if current:
        return _scope(current, _SOURCE_CURRENT, query)
    if not state.get("followup_carry"):
        return TimeScope(None, None, _SOURCE_NONE)

    prev_sql = str(state.get("previous_sql") or "")
    found = extract_time_scope_from_sql(prev_sql)
    if found:
        return _scope(found, _SOURCE_PREV_SQL, prev_sql)
    prev_query = str(state.get("previous_query") or "")
    found = extract_time_scope_from_text(prev_query)
    if found:
        return _scope(found, _SOURCE_PREV_QUERY, prev_query)

    for record in reversed(list(state.get("messages") or [])):
        if not isinstance(record, Mapping):
            continue
        rec_sql = str(record.get("sql") or "")
        found = extract_time_scope_from_sql(rec_sql)
        if found:
            return _scope(found, _SOURCE_MESSAGES, rec_sql)
        rec_query = str(record.get("query") or "")
        found = extract_time_scope_from_text(rec_query)
        if found:
            return _scope(found, _SOURCE_MESSAGES, rec_query)

    assumption = str(state.get("previous_default_assumption") or state.get("default_assumption") or "")
    found = extract_time_scope_from_assumption(assumption)
    if found:
        return _scope(found, _SOURCE_DEFAULT, assumption)
    return TimeScope(None, None, _SOURCE_NONE)


def time_inheritance_directive(state: Mapping | None) -> str:
    """生成给 SQL prompt 的显式时间继承指令；无继承时返回空串。"""
    scope = resolve_time_scope(state)
    if not scope.inherited or not scope.has_range:
        return ""
    return (
        f"时间继承：当前问题未指定时间，沿用上一轮时间范围 {scope.human()}"
        f"（date_id BETWEEN {scope.start} AND {scope.end}）；"
        f"若当前问题明确指定时间，则以当前问题为准。"
    )


def _compact_sql(sql: str) -> str:
    return re.sub(r"[\s`]+", "", str(sql or "").lower())


def sql_has_time_scope(sql: str, scope: TimeScope) -> bool:
    """SQL 是否包含指定时间范围（date_id BETWEEN 或 date_id >=/<= 成对）。"""
    if not scope.has_range:
        return True
    compact = _compact_sql(sql)
    start, end = str(scope.start), str(scope.end)
    if re.search(rf"date_idbetween{start}and{end}", compact):
        return True
    if re.search(rf"date_id(?:>=|>){start}.{{0,100}}?date_id(?:<=|<){end}", compact):
        return True
    return False
