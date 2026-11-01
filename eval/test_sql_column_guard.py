"""输出列守卫（app/agent/sql_column_guard.py）单元测试。

纯 Python，无 LLM、无数据库、无题号硬编码：
    .venv\\Scripts\\python.exe eval\\test_sql_column_guard.py
    .venv\\Scripts\\python.exe -m unittest eval.test_sql_column_guard -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agent.sql_column_guard import (  # noqa: E402
    check_sql,
    format_violations,
    normalize_order_by,
    order_by_preserved,
)


def _types(question: str, sql: str) -> list[str]:
    return [item["type"] for item in check_sql(question, sql)]


class SqlColumnGuardTest(unittest.TestCase):
    # --- 输出列：只返回 ID / ID + 名称 -------------------------------------------------
    def test_id_only_customer_is_extra_id_and_missing_name(self):
        question = "下单次数最多的前 5 位客户是谁？次数相同时按客户编号升序。"
        sql = ("SELECT customer_id, COUNT(order_id) AS order_count\n"
               "FROM fact_order\n"
               "GROUP BY customer_id\n"
               "ORDER BY order_count DESC, customer_id ASC\n"
               "LIMIT 5;")
        self.assertEqual(sorted(_types(question, sql)), ["extra_id", "missing_name"])

    def test_id_plus_name_is_still_extra_id(self):
        question = "下单次数最多的前 5 位客户是谁？次数相同时按客户编号升序。"
        sql = ("SELECT c.customer_id, c.customer_name, COUNT(*) AS order_count\n"
               "FROM dim_customer c\n"
               "JOIN fact_order o ON c.customer_id = o.customer_id\n"
               "GROUP BY c.customer_id, c.customer_name\n"
               "ORDER BY order_count DESC, c.customer_id ASC\n"
               "LIMIT 5;")
        self.assertEqual(_types(question, sql), ["extra_id"])

    def test_name_plus_count_is_clean(self):
        question = "下单次数最多的前 5 位客户是谁？请列出客户姓名和下单次数；次数相同时按客户编号升序。"
        sql = ("SELECT c.customer_name AS 客户姓名, COUNT(*) AS 下单次数\n"
               "FROM fact_order f\n"
               "JOIN dim_customer c ON f.customer_id = c.customer_id\n"
               "GROUP BY c.customer_id, c.customer_name\n"
               "ORDER BY 下单次数 DESC, c.customer_id ASC\n"
               "LIMIT 5")
        self.assertEqual(_types(question, sql), [])

    def test_order_columns_allowed_by_question(self):
        question = "广东省的订单都卖了些什么？给出订单号、商品名称和下单日期。"
        sql = ("SELECT o.order_id, p.product_name, d.date_id AS order_date\n"
               "FROM fact_order o\n"
               "JOIN dim_region r ON o.region_id = r.region_id\n"
               "JOIN dim_product p ON o.product_id = p.product_id\n"
               "JOIN dim_date d ON o.date_id = d.date_id\n"
               "WHERE r.province = '广东省';")
        self.assertEqual(_types(question, sql), [])

    def test_order_amount_topn_with_id_sort_is_clean(self):
        question = "订单金额最高的前 5 笔订单是哪些？金额相同时按订单编号升序。"
        sql = ("SELECT order_id AS 订单号, ROUND(order_amount, 2) AS 订单金额\n"
               "FROM fact_order\n"
               "ORDER BY order_amount DESC, order_id ASC\n"
               "LIMIT 5")
        self.assertEqual(_types(question, sql), [])

    # --- SELECT * ---------------------------------------------------------------------
    def test_select_star(self):
        self.assertEqual(_types("查询所有订单数据", "SELECT * FROM fact_order"), ["select_star"])

    # --- 表达式内 _id 不判为输出 ID -----------------------------------------------------
    def test_date_format_expression_id_is_not_extra_id(self):
        question = "每个月的订单总金额是多少？"
        sql = ("SELECT DATE_FORMAT(STR_TO_DATE(CAST(date_id AS CHAR), '%Y%m%d'), '%Y-%m') AS month,\n"
               "       SUM(order_amount) AS total_order_amount\n"
               "FROM fact_order\n"
               "GROUP BY DATE_FORMAT(STR_TO_DATE(CAST(date_id AS CHAR), '%Y%m%d'), '%Y-%m')\n"
               "ORDER BY month")
        self.assertNotIn("extra_id", _types(question, sql))

    def test_month_function_id_is_not_extra_id(self):
        question = "每个月的订单总金额是多少？"
        sql = ("SELECT MONTH(date_id) AS 月份, SUM(order_amount) AS 总额 FROM fact_order "
               "GROUP BY MONTH(date_id)")
        self.assertNotIn("extra_id", _types(question, sql))

    def test_bare_customer_id_is_extra_id(self):
        question = "每位客户的消费金额是多少？请列出客户姓名和消费金额。"
        sql = ("SELECT customer_id, COUNT(*) AS order_count FROM fact_order "
               "GROUP BY customer_id")
        self.assertIn("extra_id", _types(question, sql))

    def test_order_id_allowed_when_question_asks_order(self):
        question = "订单金额最高的前 5 笔订单是哪些？给出订单号和金额。"
        sql = ("SELECT order_id, ROUND(amount, 2) AS 订单金额 FROM fact_order "
               "ORDER BY order_id LIMIT 5")
        self.assertEqual(_types(question, sql), [])

    # --- 多轮历史注入：意图只看“当前问题：”之后 -----------------------------------------
    HISTORY_WITH_NAME = (
        "对话历史：\n"
        "用户：2025 年 1 月 1 日当天有哪些订单？给出订单号和客户姓名。\n"
        "助手：SQL：SELECT o.order_id, c.customer_name FROM fact_order o "
        "JOIN dim_customer c ON o.customer_id = c.customer_id WHERE o.date_id = 20250101；"
        "结果 2 行，前 2 行：[{\"order_id\": \"ORD20250101001\", \"customer_name\": \"李伟\"}]\n"
        "当前问题："
    )

    def test_history_name_words_do_not_trigger_missing_name(self):
        question = (self.HISTORY_WITH_NAME
                    + "其中下单次数超过 6 次的客户有哪些？给出姓名和下单次数。")
        sql = ("SELECT c.customer_name, COUNT(*) AS order_count FROM fact_order f "
               "JOIN dim_customer c ON f.customer_id = c.customer_id "
               "GROUP BY c.customer_name HAVING COUNT(*) > 6")
        self.assertEqual(_types(question, sql), [])

    def test_history_name_words_do_not_trigger_missing_name_without_name_column(self):
        question = self.HISTORY_WITH_NAME + "下单次数超过 6 次的有几位？"
        sql = ("SELECT COUNT(*) AS order_count FROM fact_order o "
               "GROUP BY o.customer_id HAVING COUNT(*) > 6")
        self.assertNotIn("missing_name", _types(question, sql))

    def test_no_current_question_marker_keeps_single_turn_behavior(self):
        question = "广东省的订单都卖了些什么？给出订单号和下单日期。"
        sql = "SELECT order_id, date_id FROM fact_order"
        self.assertEqual(_types(question, sql), [])
        # 单轮文本本身就是意图输入：问姓名但 SELECT 无名称列仍应报 missing_name
        single_turn = "下单次数最多的前 5 位客户是谁？请列出客户姓名和下单次数。"
        id_only_sql = "SELECT customer_id, COUNT(*) AS cnt FROM fact_order GROUP BY customer_id"
        self.assertIn("missing_name", _types(single_turn, id_only_sql))

    def test_select_table_alias_star(self):
        self.assertEqual(_types("查询所有订单数据", "SELECT o.* FROM fact_order o"), ["select_star"])

    # --- GROUP BY 粒度 -----------------------------------------------------------------
    def test_region_id_grouping_is_group_granularity(self):
        question = "订单数最少的 3 个大区是哪些？订单数相同时按大区名称升序。"
        sql = ("SELECT r.region_name, COUNT(o.order_id) AS order_count\n"
               "FROM dim_region r\n"
               "LEFT JOIN fact_order o ON r.region_id = o.region_id\n"
               "GROUP BY r.region_id, r.region_name\n"
               "ORDER BY order_count ASC, r.region_name ASC\n"
               "LIMIT 3;")
        self.assertEqual(_types(question, sql), ["group_granularity"])

    def test_region_name_grouping_is_clean(self):
        question = "订单数最少的 3 个大区是哪些？订单数相同时按大区名称升序。"
        sql = ("SELECT r.region_name, COUNT(o.order_id) AS order_count\n"
               "FROM dim_region r\n"
               "LEFT JOIN fact_order o ON r.region_id = o.region_id\n"
               "GROUP BY r.region_name\n"
               "ORDER BY order_count ASC, r.region_name ASC\n"
               "LIMIT 3;")
        self.assertEqual(_types(question, sql), [])

    def test_category_grouped_by_product_id_is_group_granularity(self):
        question = "各品类的销售额分别是多少？"
        sql = ("SELECT p.category, SUM(f.order_amount) AS sales\n"
               "FROM fact_order f JOIN dim_product p ON f.product_id = p.product_id\n"
               "GROUP BY p.product_id, p.category")
        self.assertEqual(_types(question, sql), ["group_granularity"])

    def test_customer_entity_grouping_is_clean(self):
        question = "每位客户的消费金额是多少？"
        sql = ("SELECT c.customer_name, SUM(f.order_amount) AS amount\n"
               "FROM fact_order f JOIN dim_customer c ON f.customer_id = c.customer_id\n"
               "GROUP BY c.customer_id, c.customer_name")
        self.assertEqual(_types(question, sql), [])

    # --- 解析健壮性 -------------------------------------------------------------------
    def test_comments_and_literals_are_ignored(self):
        question = "下单次数最多的前 5 位客户是谁？请列出客户姓名和下单次数。"
        sql = ("SELECT c.customer_name, COUNT(*) AS order_count -- customer_id 仅注释\n"
               "FROM fact_order f JOIN dim_customer c ON f.customer_id = c.customer_id\n"
               "WHERE c.customer_name <> 'customer_id'\n"
               "GROUP BY c.customer_name\n"
               "ORDER BY order_count DESC LIMIT 5")
        self.assertEqual(_types(question, sql), [])

    def test_outer_select_of_subquery_is_used(self):
        question = "订单数最少的 3 个大区是哪些？订单数相同时按大区名称升序。"
        sql = ("SELECT t.region_name, COUNT(o.order_id) AS cnt\n"
               "FROM (SELECT region_id, region_name FROM dim_region) t\n"
               "JOIN fact_order o ON o.region_id = t.region_id\n"
               "GROUP BY t.region_name\n"
               "ORDER BY cnt ASC LIMIT 3")
        # 子查询里的 region_id 不参与外层判断；外层按 region_name 分组
        self.assertEqual(_types(question, sql), [])

    def test_violation_text_format(self):
        violations = check_sql("查询所有订单数据", "SELECT * FROM fact_order")
        texts = format_violations(violations)
        self.assertEqual(len(texts), 1)
        self.assertTrue(texts[0].startswith("select_star: "))

    # --- 修复通道 ORDER BY 不变式 -------------------------------------------------------
    def test_order_by_preserved_ignores_whitespace_case_and_explicit_asc(self):
        before = ("SELECT c.customer_name, COUNT(*) AS cnt FROM fact_order f "
                  "JOIN dim_customer c ON f.customer_id = c.customer_id "
                  "GROUP BY c.customer_name ORDER BY cnt  DESC,\n c.customer_name ASC LIMIT 5;")
        after = ("SELECT c.customer_name, COUNT(*) AS cnt FROM fact_order f "
                 "JOIN dim_customer c ON f.customer_id = c.customer_id "
                 "GROUP BY c.customer_name ORDER BY cnt DESC, c.customer_name LIMIT 5")
        self.assertEqual(normalize_order_by(before), "cnt desc, c.customer_name")
        self.assertTrue(order_by_preserved(before, after))

    def test_repair_with_changed_tiebreaker_is_rejected(self):
        before = ("SELECT o.customer_id, COUNT(*) AS cnt FROM fact_order o "
                  "GROUP BY o.customer_id ORDER BY cnt DESC, o.customer_id ASC LIMIT 5")
        # 修复版把并列兜底键改成姓名 → 必须拒绝（排序键变化）
        repaired = ("SELECT c.customer_name, COUNT(*) AS cnt FROM fact_order o "
                    "JOIN dim_customer c ON o.customer_id = c.customer_id "
                    "GROUP BY c.customer_name ORDER BY cnt DESC, c.customer_name ASC LIMIT 5")
        self.assertFalse(order_by_preserved(before, repaired))

    def test_repair_with_flipped_direction_is_rejected(self):
        before = "SELECT province, COUNT(*) AS cnt FROM dim_region GROUP BY province ORDER BY cnt DESC"
        repaired = "SELECT province, COUNT(*) AS cnt FROM dim_region GROUP BY province ORDER BY cnt ASC"
        self.assertFalse(order_by_preserved(before, repaired))

    def test_repair_dropping_order_by_is_rejected(self):
        before = "SELECT province, COUNT(*) AS cnt FROM dim_region GROUP BY province ORDER BY cnt DESC"
        repaired = "SELECT province, COUNT(*) AS cnt FROM dim_region GROUP BY province"
        self.assertFalse(order_by_preserved(before, repaired))

    def test_empty_sql_has_no_violation(self):
        self.assertEqual(check_sql("任意问题", ""), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
