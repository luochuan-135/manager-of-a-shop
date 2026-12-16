"""F-115 取值绑定守卫聚焦单测：只在过滤上下文里认绑定（纯函数，无 LLM / DB）。

旧实现是“全 SQL 子串匹配”：同一个取值出现在 SELECT 别名、字符串、ORDER BY 或
注释里也会被算作已绑定，可放行全量聚合。现在只在 WHERE / HAVING / JOIN … ON
子句文本里匹配。运行方式见 README 的“测试”一节。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent.entity_values import (  # noqa: E402
    _filter_context_text,
    check_value_binding,
)


def test_value_in_where_is_bound():
    sql = ("SELECT SUM(order_amount) FROM fact_order f JOIN dim_product p "
           "ON f.product_id = p.product_id WHERE p.brand = '华为'")
    assert check_value_binding(sql, ["华为"]) == []


def test_value_only_in_select_alias_is_not_bound():
    sql = "SELECT SUM(order_amount) AS 华为 FROM fact_order"
    assert check_value_binding(sql, ["华为"]) == ["华为"]


def test_value_only_in_select_string_literal_is_not_bound():
    sql = "SELECT '华为' AS label, SUM(order_amount) FROM fact_order"
    assert check_value_binding(sql, ["华为"]) == ["华为"]


def test_value_only_in_block_comment_is_not_bound():
    sql = "SELECT SUM(order_amount) /* 华为 */ FROM fact_order"
    assert check_value_binding(sql, ["华为"]) == ["华为"]


def test_where_inside_line_comment_does_not_count():
    sql = "SELECT SUM(order_amount) FROM fact_order -- WHERE brand = '华为'"
    assert check_value_binding(sql, ["华为"]) == ["华为"]


def test_value_only_in_order_by_is_not_bound():
    sql = ("SELECT p.brand, SUM(f.order_amount) FROM fact_order f "
           "JOIN dim_product p ON f.product_id = p.product_id "
           "GROUP BY p.brand ORDER BY '华为'")
    assert check_value_binding(sql, ["华为"]) == ["华为"]


def test_value_elsewhere_does_not_mask_missing_where_value():
    sql = ("SELECT '华为' AS tag, SUM(order_amount) FROM fact_order f "
           "JOIN dim_product p ON f.product_id = p.product_id WHERE p.brand = '苹果'")
    assert check_value_binding(sql, ["华为"]) == ["华为"]


def test_value_in_having_is_bound():
    sql = ("SELECT p.brand, SUM(f.order_amount) FROM fact_order f "
           "JOIN dim_product p ON f.product_id = p.product_id GROUP BY p.brand "
           "HAVING SUM(f.order_amount) > 100 AND p.brand = '华为'")
    assert check_value_binding(sql, ["华为"]) == []


def test_value_in_join_on_is_bound():
    sql = ("SELECT SUM(f.order_amount) FROM fact_order f JOIN dim_product p "
           "ON f.product_id = p.product_id AND p.brand = '华为'")
    assert check_value_binding(sql, ["华为"]) == []


def test_value_in_subquery_where_is_bound():
    sql = ("SELECT SUM(order_amount) FROM fact_order WHERE product_id IN "
           "(SELECT product_id FROM dim_product WHERE brand = '华为')")
    assert check_value_binding(sql, ["华为"]) == []


def test_where_boundary_respects_parentheses():
    sql = ("SELECT p.brand, SUM(f.order_amount) FROM fact_order f "
           "JOIN dim_product p ON f.product_id = p.product_id "
           "WHERE f.date_id BETWEEN 20250101 AND 20250131 AND p.brand = '华为' "
           "GROUP BY p.brand ORDER BY SUM(f.order_amount) DESC LIMIT 5")
    assert check_value_binding(sql, ["华为"]) == []


def test_wildcard_fragment_still_supported():
    sql = "SELECT * FROM dim_product WHERE lower(product_name) like '%iphone 15 pro%'"
    assert check_value_binding(sql, ["%iPhone 15 Pro%"]) == []


def test_case_insensitive_matching():
    sql = "SELECT * FROM dim_product WHERE lower(product_name) = 'iphone 15 pro'"
    assert check_value_binding(sql, ["iPhone 15 Pro"]) == []


def test_quoted_string_containing_where_keyword_does_not_open_filter_context():
    sql = "SELECT 'WHERE brand = 华为' AS note, SUM(order_amount) FROM fact_order"
    assert check_value_binding(sql, ["华为"]) == ["华为"]


def test_multiple_values_partial_missing_unchanged():
    sql = "SELECT * FROM fact_order WHERE brand = '华为'"
    assert check_value_binding(sql, ["华为", "鞋靴"]) == ["鞋靴"]
    assert _filter_context_text(sql).find("华为") >= 0


def test_empty_values_short_circuit():
    assert check_value_binding("SELECT 1", []) == []


def test_sql_without_filter_clause_is_all_missing():
    assert check_value_binding("SELECT SUM(order_amount) FROM fact_order", ["华为"]) == ["华为"]
