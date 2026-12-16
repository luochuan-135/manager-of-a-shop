"""Stage 1: MT_D006#2 时间继承规则回归测试（纯函数，无 LLM/DB）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent.history import build_turn_input, render_history_block  # noqa: E402
from app.agent.time_context import (  # noqa: E402
    TIMEZONE,
    TimeScope,
    extract_time_scope_from_assumption,
    extract_time_scope_from_sql,
    extract_time_scope_from_text,
    resolve_time_scope,
    sql_has_time_scope,
    time_inheritance_directive,
)


def _d006_t1_state() -> dict:
    sql = (
        "SELECT dp.category, SUM(fo.order_amount) AS sales_amount "
        "FROM fact_order fo JOIN dim_product dp ON fo.product_id = dp.product_id "
        "WHERE fo.date_id BETWEEN 20250101 AND 20250131 "
        "GROUP BY dp.category ORDER BY sales_amount DESC, dp.category ASC"
    )
    return {
        "query": "2025 年 1 月各品类的销售额是多少？按销售额从高到低排序，销售额相同时按品类名升序。",
        "behavior": "answer",
        "sql": sql,
        "messages": [{
            "query": "2025 年 1 月各品类的销售额是多少？按销售额从高到低排序，销售额相同时按品类名升序。",
            "behavior": "answer",
            "sql": sql,
            "message": "",
            "result_row_count": 6,
        }],
        "turn_count": 1,
        "bound_values": [],
        "table_infos": [],
        "metric_infos": [],
    }


def test_mt_d006_t2_prompt_contains_explicit_time_inheritance_directive():
    """最小复现：D006 Turn2 未指定时间，历史块必须显式声明沿用上一轮时间范围。"""
    state = build_turn_input(
        "再看一下各大区的销售额，按销售额从高到低排序，相同时按大区名升序。",
        _d006_t1_state(),
    )
    assert state["followup_carry"] is True
    block = render_history_block(state)
    assert "时间继承" in block
    assert "2025-01-01 至 2025-01-31" in block
    assert "20250101" in block and "20250131" in block
    scope = resolve_time_scope(state)
    assert scope.inherited is True
    assert scope.source == "previous_sql"
    assert (scope.start, scope.end) == (20250101, 20250131)
    assert scope.timezone == TIMEZONE == "Asia/Shanghai"


def test_current_explicit_time_overrides_previous_and_no_directive():
    state = build_turn_input("那 2025 年 2 月呢？", _d006_t1_state())
    scope = resolve_time_scope(state)
    assert scope.source == "current_query" and scope.inherited is False
    assert (scope.start, scope.end) == (20250201, 20250228)
    assert time_inheritance_directive(state) == ""
    assert "时间继承" not in render_history_block(state)


def test_priority_previous_sql_beats_previous_query():
    state = {
        "query": "再看一下各大区销售额以上个月为准",
        "followup_carry": True,
        "previous_sql": "SELECT SUM(order_amount) FROM fact_order WHERE date_id BETWEEN 20250101 AND 20250131",
        "previous_query": "2025 年 3 月各品类销售额",
        "messages": [],
    }
    scope = resolve_time_scope(state)
    assert scope.source == "previous_sql"
    assert (scope.start, scope.end) == (20250101, 20250131)


def test_fallback_to_previous_query_when_previous_sql_has_no_time():
    state = {
        "query": "再看一下各大区销售额",
        "followup_carry": True,
        "previous_sql": "SELECT 1",
        "previous_query": "2025 年 3 月各品类销售额是多少？",
        "messages": [],
    }
    scope = resolve_time_scope(state)
    assert scope.source == "previous_query"
    assert (scope.start, scope.end) == (20250301, 20250331)


def test_fallback_to_messages_and_default_assumption():
    msg_state = {
        "query": "再看一下各大区销售额",
        "followup_carry": True,
        "previous_sql": "",
        "previous_query": "各品类销售额",
        "messages": [{"query": "各品类销售额", "sql": "SELECT SUM(x) FROM t WHERE d.date_id BETWEEN 20250201 AND 20250228"}],
    }
    scope = resolve_time_scope(msg_state)
    assert scope.source == "messages"
    assert (scope.start, scope.end) == (20250201, 20250228)

    assumption_state = {
        "query": "再看一下各大区销售额",
        "followup_carry": True,
        "previous_sql": "",
        "previous_query": "各品类销售表现",
        "previous_default_assumption": "销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31",
        "messages": [],
    }
    scope = resolve_time_scope(assumption_state)
    assert scope.source == "default_assumption"
    assert (scope.start, scope.end) == (20250101, 20250331)
    assert "时间继承" in time_inheritance_directive(assumption_state)


def test_non_followup_and_missing_context_do_not_inherit():
    prev = _d006_t1_state()
    independent = build_turn_input("各品类销售额", prev)
    assert independent["followup_carry"] is False
    scope = resolve_time_scope(independent)
    assert scope.source == "none" and scope.inherited is False
    assert time_inheritance_directive(independent) == ""
    assert "时间继承" not in render_history_block(independent)


def test_time_extraction_rules_and_calendar_boundaries():
    assert extract_time_scope_from_text("2025 年 2 月各品类销售额") == (20250201, 20250228)
    assert extract_time_scope_from_text("2024 年 2 月各品类销售额") == (20240201, 20240229)
    assert extract_time_scope_from_text("2025 年第四季度整体销售") == (20251001, 20251231)
    assert extract_time_scope_from_text("2025 年三月各品牌销售额") == (20250301, 20250331)
    assert extract_time_scope_from_text("2025 年 1 月 1 日至 3 月 31 日销售额") == (20250101, 20250331)
    assert extract_time_scope_from_text("2025 年各品牌销售额") == (20250101, 20251231)
    # 无年份 / 相对时间不编造
    assert extract_time_scope_from_text("上个月各品类销售额") is None
    assert extract_time_scope_from_text("1 月各品类销售额") is None
    assert extract_time_scope_from_sql("SELECT 1 WHERE fo.date_id BETWEEN 20250101 AND 20250131") == (20250101, 20250131)
    assert extract_time_scope_from_assumption("时间=2025-01-01~2025-03-31") == (20250101, 20250331)


def test_sql_has_time_scope_detection():
    scope = TimeScope(20250101, 20250131, "previous_sql")
    assert sql_has_time_scope(
        "SELECT SUM(f.order_amount) FROM fact_order f WHERE f.date_id BETWEEN 20250101 AND 20250131", scope)
    assert sql_has_time_scope(
        "SELECT 1 FROM t WHERE `d`.`date_id` >= 20250101 AND `d`.`date_id` <= 20250131", scope)
    assert not sql_has_time_scope(
        "SELECT dr.region_name, SUM(fo.order_amount) FROM fact_order fo JOIN dim_region dr ON fo.region_id = dr.region_id GROUP BY dr.region_name",
        scope,
    )
    assert sql_has_time_scope("SELECT 1", TimeScope(None, None, "none"))
