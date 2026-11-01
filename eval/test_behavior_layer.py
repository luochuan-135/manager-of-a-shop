"""C5 行为层单元测试（纯规则 + 节点；不依赖 LLM，DB 用桩替代）。

运行：
    .venv\\Scripts\\python.exe eval\\test_behavior_layer.py
    .venv\\Scripts\\python.exe -m unittest eval.test_behavior_layer -v
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langgraph.constants import END  # noqa: E402

import app.agent.nodes.sql_value_binding_guard as guard_module  # noqa: E402
from app.agent.entity_values import (  # noqa: E402
    check_value_binding,
    extract_entity_candidates,
)
from app.agent.graph import (  # noqa: E402
    route_after_behavior,
    route_after_correct_guard,
    route_after_no_data_check,
    route_after_sql_output_guard,
    route_after_value_binding,
)
import app.agent.graph as graph_module  # noqa: E402
from app.agent.nodes.behavior_router import (  # noqa: E402
    behavior_router,
    has_prior_context,
    is_followup_question,
    is_pure_social,
    pre_route,
)
from app.agent.nodes.execute_sql import execute_sql  # noqa: E402
import app.agent.nodes.generate_sql as generate_sql_module  # noqa: E402
from app.agent.nodes.generate_sql import (  # noqa: E402
    RETRY_INSTRUCTION,
    build_prompt_query,
    build_query_with_default,
)
from app.agent.nodes.no_data_check import no_data_check  # noqa: E402
from app.agent.nodes.sql_output_guard import (  # noqa: E402
    classify_sql_output,
    is_select_like,
    normalize_sql_candidate,
    sql_output_guard,
)
from app.agent.nodes.sql_value_binding_guard import sql_value_binding_guard  # noqa: E402
from eval.run_probes_D0 import _failure_types, _judge, _summary  # noqa: E402

CATALOG = {
    "brand": ["苹果", "三星", "华为", "戴森", "美的", "耐克", "阿迪达斯", "优衣库", "李维斯", "雀巢", "蒙牛",
              "乐事", "奥利奥", "亚马逊", "Instant Pot"],
    "category": ["手机数码", "家用电器", "鞋靴", "服饰", "食品饮料", "休闲零食"],
    "member_level": ["黄金", "白银", "青铜", "铂金"],
    "province": ["广东省", "浙江省", "四川省", "北京市", "上海市", "湖北省"],
    "region_name": ["华南", "华东", "西南", "华北", "华中"],
    "customer_name": ["李伟", "王芳", "张敏", "刘洋", "陈静", "赵磊", "黄秀英", "吴斌", "周燕", "徐浩",
                      "孙丽", "马强", "朱玲", "胡杰", "高梅", "林峰", "何娜", "郭涛", "邓慧", "曹瑞"],
    "product_name": ["iPhone 15 Pro", "Galaxy S24 Ultra", "Mate 60 Pro", "戴森 V15 吸尘器",
                     "美的空调 KFR-35GW", "耐克 Air Max 270 运动鞋", "阿迪达斯 Ultraboost 跑鞋",
                     "优衣库 Heattech 保暖夹克", "李维斯 501 牛仔裤", "雀巢金牌速溶咖啡",
                     "蒙牛纯牛奶 250ml*12", "乐事原味薯片 150g", "奥利奥巧克力夹心饼干",
                     "Kindle Paperwhite 电子书", "Instant Pot 多功能电压力锅"],
}


class _Writer:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def __call__(self, item: dict) -> None:
        self.items.append(item)


class _Runtime:
    def __init__(self, repository, writer: _Writer) -> None:
        self.context = {"dw_mysql_repository": repository}
        self.stream_writer = writer


class _StubRepository:
    def __init__(self, existing: set[tuple[str, str]], catalog: dict[str, list[str]] | None = None,
                 combo_result: bool | None = None, raise_on_any: bool = False) -> None:
        self.existing = existing
        self.catalog = catalog or CATALOG
        self.combo_result = combo_result
        self.raise_on_any = raise_on_any

    async def dimension_value_exists(self, column_hint: str, value: str) -> bool:
        return (column_hint, value) in self.existing

    async def dimension_value_exists_any(self, value: str) -> list[str]:
        if self.raise_on_any:
            raise RuntimeError("stub db down")
        return sorted({hint for hint, item in self.existing if item.lower() == value.lower()})

    async def dimension_combination_exists(self, pairs: list[tuple[str, str]]) -> bool | None:
        return self.combo_result

    async def get_dimension_catalog(self, limit: int = 30) -> dict[str, list[str]]:
        return {key: values[:limit] for key, values in self.catalog.items()}


class _ExecStubRepository:
    """D0R2-1：只记录 execute_sql 调用次数，不连库。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def execute_sql(self, sql: str) -> list[dict]:
        self.calls.append(sql)
        return [{"ok": 1}]


class PreRouteDefaultTest(unittest.TestCase):
    def test_category_performance_is_default(self):
        result = pre_route("各品类卖得怎么样？", CATALOG)
        self.assertEqual(result["behavior"], "default")
        self.assertIn("销售额", result["default_assumption"])

    def test_monthly_trend_is_default(self):
        result = pre_route("各月销售走势如何？", CATALOG)
        self.assertEqual(result["behavior"], "default")
        self.assertIn("SUM(order_amount)", result["default_assumption"])

    def test_category_overall_performance_is_default(self):
        result = pre_route("看一下手机数码这个品类在 2025 年第一季度的整体表现。", CATALOG)
        self.assertEqual(result["behavior"], "default")
        self.assertIn("2025-01-01~2025-03-31", result["default_assumption"])


class PreRouteClarifyTest(unittest.TestCase):
    def test_sales_situation_is_clarify(self):
        result = pre_route("看下销售情况。", CATALOG)
        self.assertEqual(result["behavior"], "clarify")
        self.assertTrue(result["clarify_question"])

    def test_province_situation_is_clarify(self):
        result = pre_route("广东那边的情况怎么样？", CATALOG)
        self.assertEqual(result["behavior"], "clarify")
        self.assertTrue(result["message"])

    def test_customer_average_spend_is_clarify(self):
        result = pre_route("客户平均花多少钱？", CATALOG)
        self.assertEqual(result["behavior"], "clarify")


class PreRouteNoDataTest(unittest.TestCase):
    def test_unknown_brand_needs_value_check(self):
        result = pre_route("看一下特斯拉这个品牌的销售表现。", CATALOG)
        self.assertEqual(result["behavior"], "needs_value_check")
        self.assertEqual(result["value_probe"], {"column_hint": "brand", "value": "特斯拉"})

    def test_unknown_brand_xiaomi_needs_value_check(self):
        result = pre_route("小米这个品牌 2025 年第一季度卖了多少？", CATALOG)
        self.assertEqual(result["behavior"], "needs_value_check")
        self.assertEqual(result["value_probe"]["column_hint"], "brand")
        self.assertEqual(result["value_probe"]["value"], "小米")

    def test_unknown_customer_needs_value_check(self):
        result = pre_route("客户王小明 2025 年第一季度的消费总额是多少？", CATALOG)
        self.assertEqual(result["behavior"], "needs_value_check")
        self.assertEqual(result["value_probe"], {"column_hint": "customer_name", "value": "王小明"})


class PreRouteNonSqlTest(unittest.TestCase):
    def test_definition_is_non_sql(self):
        result = pre_route("解释一下销售额的定义。", CATALOG)
        self.assertEqual(result["behavior"], "non_sql")
        self.assertTrue(result["message"])

    def test_schema_list_is_non_sql(self):
        result = pre_route("列一下数据库里有哪些表。", CATALOG)
        self.assertEqual(result["behavior"], "non_sql")

    def test_write_operation_is_rejected(self):
        result = pre_route("帮我把会员等级改成铂金。", CATALOG)
        self.assertEqual(result["behavior"], "non_sql")
        self.assertIn("只读", result["message"])


class SqlOutputGuardTest(unittest.TestCase):
    def test_normal_select_is_not_intercepted(self):
        writer = _Writer()
        state = {"sql": "```sql\nSELECT category, SUM(order_amount) AS 销售额 FROM fact_order;\n```"}
        result = asyncio.run(sql_output_guard(state, _Runtime(None, writer)))
        # D0R2-2：守卫不写 behavior，改用 output_guard_blocked 表达放行
        self.assertNotIn("behavior", result)
        self.assertFalse(result["output_guard_blocked"])
        self.assertTrue(result["sql"].startswith("SELECT"))
        self.assertEqual(writer.items, [{"stage": "SQL输出守卫"}])

    def test_chinese_explanation_is_intercepted(self):
        writer = _Writer()
        result = asyncio.run(sql_output_guard({"sql": "这个问题的销售额需要按品类分组统计。"}, _Runtime(None, writer)))
        # D0R2-2：拦截只置空 sql + 标记 output_guard_blocked，不再改写 behavior
        self.assertNotIn("behavior", result)
        self.assertTrue(result["output_guard_blocked"])
        self.assertEqual(result["sql"], "")
        self.assertTrue(result["message"])
        self.assertTrue(result["intercept_reason"].startswith("sql_output_guard"))

    def test_empty_sql_is_intercepted(self):
        writer = _Writer()
        result = asyncio.run(sql_output_guard({"sql": "   "}, _Runtime(None, writer)))
        self.assertNotIn("behavior", result)
        self.assertTrue(result["output_guard_blocked"])
        self.assertEqual(result["sql"], "")


class NoDataCheckTest(unittest.TestCase):
    def test_missing_value_returns_no_data(self):
        writer = _Writer()
        repository = _StubRepository(existing={("brand", "苹果")})
        state = {"value_probe": {"column_hint": "brand", "value": "特斯拉"}}
        result = asyncio.run(no_data_check(state, _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "no_data")
        self.assertIn("未在库中找到", result["message"])
        self.assertEqual(result["sql"], "")
        self.assertTrue(any("message" in item for item in writer.items))

    def test_existing_value_continues_answer(self):
        writer = _Writer()
        repository = _StubRepository(existing={("category", "手机数码"), ("brand", "苹果")})
        state = {"value_probe": {"column_hint": "brand", "value": "苹果"}}
        result = asyncio.run(no_data_check(state, _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "answer")
        self.assertNotIn("message", result)


class DefaultQueryTest(unittest.TestCase):
    def test_default_assumption_appended(self):
        query = build_query_with_default("各品类卖得怎么样？", "销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31")
        self.assertTrue(query.startswith("各品类卖得怎么样？"))
        self.assertIn("\n默认口径：", query)
        self.assertIn("SUM(order_amount)", query)

    def test_no_assumption_keeps_query(self):
        self.assertEqual(build_query_with_default("各品类销售额是多少？", None), "各品类销售额是多少？")
        self.assertEqual(build_query_with_default("各品类销售额是多少？", "  "), "各品类销售额是多少？")


class RouterNodeAndEdgeTest(unittest.TestCase):
    def test_clarify_node_does_not_generate_sql(self):
        writer = _Writer()
        repository = _StubRepository(existing=set())
        result = asyncio.run(behavior_router({"query": "看下销售情况。"}, _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "clarify")
        self.assertNotIn("sql", result)
        self.assertTrue(result["message"])
        self.assertTrue(any(item.get("message") for item in writer.items))

    def test_edge_clarify_ends(self):
        self.assertEqual(route_after_behavior({"behavior": "clarify"}), END)
        self.assertEqual(route_after_behavior({"behavior": "no_data"}), END)
        self.assertEqual(route_after_behavior({"behavior": "non_sql"}), END)

    def test_edge_needs_value_check_goes_to_check(self):
        self.assertEqual(route_after_behavior({"behavior": "needs_value_check"}), "no_data_check")

    def test_edge_answer_and_default_go_through_value_check(self):
        self.assertEqual(route_after_behavior({"behavior": "answer"}), "no_data_check")
        self.assertEqual(route_after_behavior({"behavior": "default"}), "no_data_check")

    def test_edge_no_data_check(self):
        self.assertEqual(route_after_no_data_check({"behavior": "no_data"}), END)
        self.assertEqual(route_after_no_data_check({"behavior": "answer"}), "extract_keywords")

    def test_edge_sql_output_guard(self):
        # D0R2-2：路由只看 output_guard_blocked，不再依赖 behavior == non_sql
        self.assertEqual(route_after_sql_output_guard({"output_guard_blocked": True}), END)
        self.assertEqual(route_after_sql_output_guard({"output_guard_blocked": False}),
                         "value_binding_guard")
        self.assertEqual(route_after_sql_output_guard({"behavior": "answer"}), "value_binding_guard")
        self.assertEqual(route_after_sql_output_guard({"behavior": "non_sql"}), "value_binding_guard")

    def test_edge_value_binding_guard(self):
        self.assertEqual(route_after_value_binding({"behavior": "no_data"}), END)
        self.assertEqual(route_after_value_binding({"behavior": "answer"}), "validate_sql")
        self.assertEqual(route_after_value_binding({"behavior": "default"}), "validate_sql")


class EntityValuesTest(unittest.TestCase):
    def test_unknown_brand_ascii_token_is_candidate(self):
        candidates = extract_entity_candidates("OPPO 手机 2025 年 1 月的销售额是多少", CATALOG)
        self.assertEqual([item["value"] for item in candidates], ["OPPO"])
        self.assertEqual(candidates[0]["source"], "pattern")
        self.assertIsNone(candidates[0]["column_hint"])

    def test_unknown_region_hits_gazetteer(self):
        candidates = extract_entity_candidates("西北大区 2025 年 1 月的销售额", CATALOG)
        self.assertEqual(candidates[0]["value"], "西北")
        self.assertEqual(candidates[0]["column_hint"], "region_name")
        self.assertEqual(candidates[0]["confidence"], "must_bind")

    def test_existing_brand_plus_unknown_product(self):
        candidates = extract_entity_candidates("华为 Mate 70 的销量", CATALOG)
        values = {item["value"] for item in candidates}
        self.assertIn("华为", values)
        self.assertIn("Mate 70", values)
        self.assertEqual([item["confidence"] for item in candidates if item["value"] == "华为"],
                         ["must_bind"])

    def test_industry_noun_split_brand(self):
        candidates = extract_entity_candidates("海尔家电这个季度的订单量", CATALOG)
        self.assertEqual([item["value"] for item in candidates], ["海尔"])

    def test_negative_generic_question_yields_no_candidate(self):
        self.assertEqual(extract_entity_candidates("各品牌的销售额是多少", CATALOG), [])

    def test_catalog_full_value_not_split_into_industry_word(self):
        candidates = extract_entity_candidates("手机数码这个品类下有哪些商品？", CATALOG)
        values = {item["value"] for item in candidates}
        self.assertIn("手机数码", values)
        self.assertNotIn("手机", values)

    def test_industry_noun_inside_catalog_span_not_split(self):
        candidates = extract_entity_candidates("买过手机数码类商品的客户都有谁？", CATALOG)
        self.assertEqual([item["value"] for item in candidates], ["手机数码"])

    def test_lead_in_prefix_trimmed(self):
        candidates = extract_entity_candidates("看一下海尔家电的销量", CATALOG)
        self.assertEqual([item["value"] for item in candidates], ["海尔"])

    def test_alias_case_insensitive_catalog_hit(self):
        candidates = extract_entity_candidates("iphone 15 pro 的销售额", CATALOG)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["value"].lower(), "iphone 15 pro")
        self.assertEqual(candidates[0]["source"], "catalog")


class CheckValueBindingTest(unittest.TestCase):
    def test_all_values_bound(self):
        sql = "SELECT SUM(order_amount) FROM fact_order f JOIN dim_product p ON f.product_id = p.product_id WHERE p.brand = '华为'"
        self.assertEqual(check_value_binding(sql, ["华为"]), [])

    def test_missing_value_is_reported(self):
        sql = "SELECT SUM(order_amount) FROM fact_order"
        self.assertEqual(check_value_binding(sql, ["华为"]), ["华为"])

    def test_like_wildcard_core_fragment(self):
        sql = "WHERE lower(product_name) like '%iphone 15 pro%'"
        self.assertEqual(check_value_binding(sql, ["%iPhone 15 Pro%"]), [])

    def test_multi_value_partial_missing(self):
        sql = "WHERE p.brand = '华为'"
        self.assertEqual(check_value_binding(sql, ["华为", "鞋靴"]), ["鞋靴"])

    def test_empty_values_pass(self):
        self.assertEqual(check_value_binding("SELECT 1", []), [])


class NoDataEntityCheckTest(unittest.TestCase):
    def test_missing_brand_returns_no_data_without_sql(self):
        writer = _Writer()
        repository = _StubRepository(existing=set())
        state = {"behavior": "answer",
                 "entity_candidates": [{"value": "OPPO", "column_hint": None,
                                        "source": "pattern", "confidence": "candidate"}]}
        result = asyncio.run(no_data_check(state, _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "no_data")
        self.assertEqual(result["sql"], "")
        self.assertIn("OPPO", result["message"])
        self.assertEqual(result["intercept_reason"], "no_data: value_not_found:OPPO")

    def test_existing_value_is_bound_for_answer(self):
        writer = _Writer()
        repository = _StubRepository(existing={("brand", "美的")})
        state = {"behavior": "answer",
                 "entity_candidates": [{"value": "美的", "column_hint": "brand",
                                        "source": "catalog", "confidence": "must_bind"}]}
        result = asyncio.run(no_data_check(state, _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "answer")
        self.assertEqual(result["bound_values"], ["美的"])

    def test_combo_empty_does_not_trigger_no_data(self):
        writer = _Writer()
        repository = _StubRepository(existing={("brand", "华为"), ("category", "鞋靴")},
                                     combo_result=False)
        state = {"behavior": "answer",
                 "entity_candidates": [
                     {"value": "华为", "column_hint": "brand", "source": "catalog",
                      "confidence": "must_bind"},
                     {"value": "鞋靴", "column_hint": "category", "source": "catalog",
                      "confidence": "must_bind"},
                 ]}
        result = asyncio.run(no_data_check(state, _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "answer")
        self.assertTrue(result["value_combo_empty"])
        self.assertNotIn("message", result)

    def test_alias_case_insensitive_existence(self):
        writer = _Writer()
        repository = _StubRepository(existing={("product_name", "iPhone 15 Pro")})
        state = {"behavior": "answer",
                 "entity_candidates": [{"value": "iphone 15 pro", "column_hint": "product_name",
                                        "source": "catalog", "confidence": "must_bind"}]}
        result = asyncio.run(no_data_check(state, _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "answer")
        self.assertEqual(result["bound_values"], ["iphone 15 pro"])

    def test_default_behavior_is_preserved(self):
        writer = _Writer()
        repository = _StubRepository(existing={("category", "手机数码")})
        state = {"behavior": "default",
                 "entity_candidates": [{"value": "手机数码", "column_hint": "category",
                                        "source": "catalog", "confidence": "must_bind"}]}
        result = asyncio.run(no_data_check(state, _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "default")

    def test_normal_aggregation_without_candidates(self):
        writer = _Writer()
        repository = _StubRepository(existing=set())
        result = asyncio.run(no_data_check({"behavior": "answer"},
                                           _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "answer")
        self.assertNotIn("bound_values", result)

    def test_probe_error_degrades_to_answer(self):
        writer = _Writer()
        repository = _StubRepository(existing=set(), raise_on_any=True)
        state = {"behavior": "answer",
                 "entity_candidates": [{"value": "华为", "column_hint": "brand",
                                        "source": "catalog", "confidence": "must_bind"}]}
        result = asyncio.run(no_data_check(state, _Runtime(repository, writer)))
        self.assertEqual(result["behavior"], "answer")
        self.assertIn("RuntimeError", result["probe_error"])


class ValueBindingGuardTest(unittest.TestCase):
    def test_bound_values_pass_through(self):
        writer = _Writer()
        state = {"behavior": "answer", "bound_values": ["华为"],
                 "sql": "SELECT SUM(order_amount) FROM fact_order f JOIN dim_product p "
                        "ON f.product_id = p.product_id WHERE p.brand = '华为'"}
        result = asyncio.run(sql_value_binding_guard(state, _Runtime(None, writer)))
        self.assertEqual(result["value_binding_missing"], [])
        self.assertNotIn("behavior", result)

    def test_repair_success_updates_sql(self):
        writer = _Writer()
        state = {"behavior": "answer", "bound_values": ["华为"],
                 "sql": "SELECT SUM(order_amount) FROM fact_order", "table_infos": []}
        repaired = ("SELECT SUM(order_amount) FROM fact_order f JOIN dim_product p "
                    "ON f.product_id = p.product_id WHERE p.brand = '华为'")
        with mock.patch.object(guard_module, "repair_value_binding_once",
                               new=mock.AsyncMock(return_value={
                                   "accepted": True, "repaired_sql": repaired})):
            result = asyncio.run(sql_value_binding_guard(state, _Runtime(None, writer)))
        self.assertEqual(result["sql"], repaired)
        self.assertTrue(result["value_binding_repaired"])
        self.assertNotIn("behavior", result)

    def test_repair_failure_returns_no_data(self):
        writer = _Writer()
        state = {"behavior": "answer", "bound_values": ["华为"],
                 "sql": "SELECT SUM(order_amount) FROM fact_order", "table_infos": []}
        with mock.patch.object(guard_module, "repair_value_binding_once",
                               new=mock.AsyncMock(return_value={
                                   "accepted": False, "repaired_sql": None})):
            result = asyncio.run(sql_value_binding_guard(state, _Runtime(None, writer)))
        self.assertEqual(result["behavior"], "no_data")
        self.assertEqual(result["sql"], "")
        self.assertIn("华为", result["message"])
        self.assertTrue(result["intercept_reason"].startswith("value_not_bound:"))

    def test_no_bound_values_pass_through(self):
        writer = _Writer()
        result = asyncio.run(sql_value_binding_guard(
            {"behavior": "answer", "sql": "SELECT SUM(order_amount) FROM fact_order"},
            _Runtime(None, writer)))
        self.assertEqual(result["value_binding_missing"], [])
        self.assertNotIn("behavior", result)


def _history_query_with_sql(current: str) -> str:
    sql = ("SELECT p.brand, SUM(f.order_amount) AS 销售额 FROM fact_order f "
           "JOIN dim_product p ON f.product_id = p.product_id "
           "WHERE f.date_id BETWEEN 20250101 AND 20250131 GROUP BY p.brand")
    return "\n".join([
        "对话历史：",
        "用户：各品牌 2025 年 1 月的销售额",
        f"助手：SQL：{sql}；结果行数：3",
        f"当前问题：{current}",
    ])


class PreRouteClarifyPriorityTest(unittest.TestCase):
    """D0-2：clarify 过触发/欠触发判定优先级（规则纯函数，不依赖 LLM/DB）。"""

    def _assert_default(self, question: str):
        result = pre_route(question, CATALOG)
        self.assertEqual(result["behavior"], "default", question)
        self.assertTrue(result.get("default_assumption"), question)

    def _assert_clarify(self, question: str):
        result = pre_route(question, CATALOG)
        self.assertEqual(result["behavior"], "clarify", question)
        self.assertTrue(result.get("clarify_question"), question)

    # --- over_trigger：可默认模糊 → default 且假设非空 ---
    def test_over_global_performance_is_default(self):
        self._assert_default("整体表现怎么样")

    def test_over_business_situation_is_default(self):
        self._assert_default("最近生意如何")

    def test_over_margin_level_is_default(self):
        self._assert_default("毛利水平大概多少")

    def test_over_customer_segment_is_default(self):
        self._assert_default("客户这块情况如何")

    # --- under_trigger：真歧义 → clarify 且追问非空 ---
    def test_under_superlative_brand_is_clarify(self):
        self._assert_clarify("表现最好的那个品牌帮我看看")

    def test_under_two_side_comparison_is_clarify(self):
        self._assert_clarify("这两家哪个更划算")

    def test_under_caliber_reference_without_history_is_clarify(self):
        self._assert_clarify("按那个口径再算一下")

    def test_under_comparison_without_object_is_clarify(self):
        self._assert_clarify("帮我对比一下，但我不确定比什么")

    def test_under_superlative_region_performance_is_clarify(self):
        self._assert_clarify("各大区哪个表现最好")

    # --- 防止过度泛化到“有指标”场景 ---
    def test_metric_with_caliber_reference_is_not_clarify(self):
        result = pre_route("各品类销售额，按那个口径算", CATALOG)
        self.assertNotEqual(result["behavior"], "clarify")
        self.assertEqual(result["behavior"], "answer")

    def test_metric_with_superlative_is_not_clarify(self):
        result = pre_route("表现最好的品类销售额", CATALOG)
        self.assertNotEqual(result["behavior"], "clarify")

    # --- turn2_repeat：有历史 + 接力短问 → 不得澄清 ---
    def test_turn2_followup_short_question_not_clarify(self):
        for current in ("这样呢", "再算一次"):
            query = _history_query_with_sql(current)
            self.assertTrue(has_prior_context(query), current)
            self.assertTrue(is_followup_question(current), current)
            result = pre_route(query, CATALOG)
            self.assertEqual(result["behavior"], "answer", current)

    def test_turn1_short_question_without_history_still_clarifies(self):
        self.assertFalse(has_prior_context("这样呢"))
        self.assertEqual(pre_route("这样呢", CATALOG)["behavior"], "clarify")

    # --- 通用词/描述词不得成为取值候选 ---
    def test_generic_words_do_not_emit_value_probe(self):
        for question in ("会员等级这块的情况怎么样", "整体表现怎么样", "表现最好的那个品牌帮我看看"):
            result = pre_route(question, CATALOG)
            self.assertIsNone(result.get("value_probe"), question)
            self.assertNotEqual(result["behavior"], "needs_value_check", question)


class ExecuteSqlHardGuardTest(unittest.TestCase):
    """D0R2-1：唯一执行入口的行为态白名单硬约束（不依赖 LLM/DB）。"""

    def _run(self, state: dict):
        writer = _Writer()
        repository = _ExecStubRepository()
        result = asyncio.run(execute_sql(state, _Runtime(repository, writer)))
        return result, writer, repository

    def _assert_blocked(self, behavior: str, sql: str, expected_reason: str):
        result, writer, repository = self._run(
            {"behavior": behavior, "sql": sql, "message": "既有话术"})
        self.assertNotIn({"stage": "执行SQL语句"}, writer.items)
        self.assertEqual(repository.calls, [])
        self.assertEqual(result["sql"], "")
        self.assertEqual(result["forbidden_execution_attempts"], 1)
        self.assertEqual(result["forbidden_execution_reason"], expected_reason)
        self.assertEqual(result["intercept_reason"], f"forbidden_execution: {expected_reason}")
        self.assertEqual(result["message"], "既有话术")
        self.assertNotIn("behavior", result)

    def test_clarify_is_rejected(self):
        self._assert_blocked("clarify", "SELECT 1", "behavior_forbidden:clarify")

    def test_no_data_is_rejected(self):
        self._assert_blocked("no_data", "SELECT 1", "behavior_forbidden:no_data")

    def test_non_sql_is_rejected(self):
        self._assert_blocked("non_sql", "SELECT 1", "behavior_forbidden:non_sql")

    def test_answer_executes_and_stage_appears(self):
        result, writer, repository = self._run({"behavior": "answer", "sql": "SELECT 1"})
        self.assertEqual(writer.items[0], {"stage": "执行SQL语句"})
        self.assertEqual(repository.calls, ["SELECT 1"])
        self.assertNotIn("behavior", result)
        self.assertEqual(result["forbidden_execution_attempts"], 0)

    def test_default_executes_and_stage_appears(self):
        result, writer, repository = self._run(
            {"behavior": "default", "sql": "SELECT 1", "default_assumption": "销售额"})
        self.assertEqual(writer.items[0], {"stage": "执行SQL语句"})
        self.assertEqual(repository.calls, ["SELECT 1"])
        self.assertNotIn("behavior", result)
        self.assertEqual(result["forbidden_execution_attempts"], 0)

    def test_empty_behavior_executes_backward_compatible(self):
        result, writer, repository = self._run({"sql": "SELECT 1"})
        self.assertEqual(writer.items[0], {"stage": "执行SQL语句"})
        self.assertEqual(repository.calls, ["SELECT 1"])
        self.assertEqual(result["forbidden_execution_attempts"], 0)

    def test_empty_sql_is_rejected_by_entry_guard(self):
        # D2-1：空 SQL 先被入口结构守卫判 non_select_text（结构拦截不递增 attempts）
        result, writer, repository = self._run({"behavior": "answer", "sql": "   "})
        self.assertNotIn({"stage": "执行SQL语句"}, writer.items)
        self.assertEqual(repository.calls, [])
        self.assertEqual(result["sql"], "")
        self.assertTrue(result["output_guard_blocked"])
        self.assertEqual(result["output_guard_blocked_reason"], "non_select_text:execute_entry")
        self.assertEqual(result["forbidden_execution_attempts"], 0)
        self.assertEqual(result["forbidden_execution_reason"], "guard_block:non_select_text")
        self.assertEqual(result["intercept_reason"],
                         "sql_output_guard[execute_entry]: non_select_text")

    def test_guard_blocked_state_rejected_once_behavior_unchanged(self):
        state = {"behavior": "non_sql", "sql": "", "message": "守卫话术",
                 "output_guard_blocked": True, "forbidden_execution_attempts": 0}
        result, writer, repository = self._run(state)
        self.assertNotIn({"stage": "执行SQL语句"}, writer.items)
        self.assertEqual(repository.calls, [])
        self.assertEqual(result["forbidden_execution_attempts"], 1)
        self.assertEqual(result["forbidden_execution_reason"], "behavior_forbidden:non_sql")
        self.assertNotIn("behavior", result)

    def test_allowed_branch_sets_counter_to_zero(self):
        result, writer, repository = self._run(
            {"behavior": "answer", "sql": "SELECT 1", "forbidden_execution_attempts": 5})
        self.assertEqual(writer.items[0], {"stage": "执行SQL语句"})
        self.assertEqual(repository.calls, ["SELECT 1"])
        self.assertEqual(result["forbidden_execution_attempts"], 0)

    def test_repeated_calls_on_same_state_stay_at_one(self):
        """节点不 mutate state：同一 state 连续调用两次各返回 1，不会累加成 2。

        若调用方把 patch 合并回 state 后再调用，会得到 2（等价两轮），
        图里每轮只有一个执行入口，不会出现这种情况。
        """
        state = {"behavior": "clarify", "sql": "SELECT 1", "message": "请补充指标"}
        first, writer, repository = self._run(state)
        second, _, _ = self._run(state)
        self.assertEqual(first["forbidden_execution_attempts"], 1)
        self.assertEqual(second["forbidden_execution_attempts"], 1)
        self.assertEqual(repository.calls, [])
        self.assertNotIn({"stage": "执行SQL语句"}, writer.items)

    def test_rejection_does_not_clear_clarify_or_default_fields(self):
        state = {"behavior": "clarify", "sql": "SELECT 1", "message": "请明确指标",
                 "clarify_question": "想查哪个指标？", "default_assumption": "销售额"}
        result, _, _ = self._run(state)
        self.assertNotIn("behavior", result)
        self.assertNotIn("clarify_question", result)
        self.assertNotIn("default_assumption", result)
        self.assertEqual(result["message"], "请明确指标")

    def test_unknown_behavior_is_rejected_by_whitelist(self):
        self._assert_blocked("needs_value_check", "SELECT 1",
                             "behavior_forbidden:needs_value_check")


class SqlOutputGuardNoBehaviorWriteTest(unittest.TestCase):
    """D0R2-2：守卫只决定「执行 / 不执行 + 文本回退」，不得写 `state.behavior`。

    用 fake runtime 直接跑节点，再手工把返回 dict 合并回原 state，验证行为态不变。
    """

    def _run(self, state: dict):
        writer = _Writer()
        result = asyncio.run(sql_output_guard(dict(state), _Runtime(None, writer)))
        return result, writer

    @staticmethod
    def _merge(state: dict, patch: dict) -> dict:
        merged = dict(state)
        merged.update(patch)
        return merged

    def _assert_blocked_patch(self, patch: dict):
        self.assertNotIn("behavior", patch)
        self.assertTrue(patch["output_guard_blocked"])
        # D0R3-1：来源标注（这些用例 correction_attempts 缺省为 0 ⇒ generate_sql）
        self.assertEqual(patch["output_guard_blocked_reason"], "non_select_text:generate_sql")
        self.assertEqual(patch["intercept_reason"],
                         "sql_output_guard[generate_sql]: non_select_text")
        self.assertEqual(patch["sql"], "")
        # answer/default 首次拦截会进入自愈重生成，此时不向流写错误文案
        if patch.get("output_guard_retries") is None:
            self.assertTrue(patch["message"])

    def test_non_select_text_blocked_without_behavior_key(self):
        state = {"sql": "这个问题的销售额需要按品类分组统计。"}
        result, writer = self._run(state)
        self._assert_blocked_patch(result)
        self.assertEqual(writer.items, [{"stage": "SQL输出守卫"}, {"message": result["message"]}])

    def test_empty_sql_blocked_without_behavior_key(self):
        result, _ = self._run({"sql": "   "})
        self._assert_blocked_patch(result)

    def test_normal_select_allowed_and_normalized(self):
        result, _ = self._run(
            {"behavior": "answer", "sql": "```sql\nSELECT brand, SUM(order_amount) AS 销售额 "
                                         "FROM fact_order;\n```"})
        self.assertNotIn("behavior", result)
        self.assertFalse(result["output_guard_blocked"])
        self.assertTrue(result["sql"].startswith("SELECT"))
        self.assertNotIn("```", result["sql"])
        self.assertFalse(result["sql"].endswith(";"))

    def test_route_ends_only_when_guard_blocked(self):
        self.assertEqual(route_after_sql_output_guard({"output_guard_blocked": True}), END)
        self.assertEqual(route_after_sql_output_guard({"output_guard_blocked": False}),
                         "value_binding_guard")
        self.assertEqual(route_after_sql_output_guard({}), "value_binding_guard")
        # 行为态不能反向影响守卫路由（non_sql 只由行为路由产生）
        self.assertEqual(route_after_sql_output_guard({"behavior": "non_sql"}),
                         "value_binding_guard")

    def test_answer_round_keeps_behavior_after_block(self):
        state = {"behavior": "answer", "sql": "我无法把这个问题转换为可执行 SQL。"}
        result, _ = self._run(state)
        self._assert_blocked_patch(result)
        self.assertEqual(result["output_guard_retries"], 1)
        merged = self._merge(state, result)
        self.assertEqual(merged["behavior"], "answer")
        # D2-1 v3：首次 generate 拦截 → 自愈重生成（第二次才 END）
        self.assertEqual(route_after_sql_output_guard(merged), "generate_sql")

    def test_clarify_round_keeps_behavior_after_block(self):
        state = {"behavior": "clarify", "sql": "这个问题的销售额需要按品类分组统计。"}
        result, _ = self._run(state)
        self._assert_blocked_patch(result)
        merged = self._merge(state, result)
        self.assertEqual(merged["behavior"], "clarify")

    def test_no_data_round_keeps_behavior_after_block(self):
        state = {"behavior": "no_data", "sql": "未在库中找到该取值。"}
        result, _ = self._run(state)
        self._assert_blocked_patch(result)
        merged = self._merge(state, result)
        self.assertEqual(merged["behavior"], "no_data")

    def test_blocked_patch_does_not_touch_clarify_or_default_fields(self):
        state = {"behavior": "default", "sql": "中文说明",
                 "default_assumption": "销售额=SUM(order_amount)",
                 "clarify_question": "想查哪个指标？"}
        result, _ = self._run(state)
        self._assert_blocked_patch(result)
        for key in ("behavior", "default_assumption", "clarify_question"):
            self.assertNotIn(key, result)

    def test_normalize_and_select_like_helpers_preserved(self):
        # value_binding_guard 依赖 normalize_sql_candidate，契约不得破坏
        self.assertEqual(normalize_sql_candidate("```sql\nSELECT 1;\n```"), "SELECT 1")
        self.assertTrue(is_select_like("select 1"))
        self.assertTrue(is_select_like("WITH t AS (SELECT 1) SELECT * FROM t"))
        self.assertFalse(is_select_like("这个问题的销售额需要按品类分组统计。"))


class CorrectSqlGuardTest(unittest.TestCase):
    """D0R3-1：`correct_sql` 之后复用同一个 `sql_output_guard` 实现，拦截后直接 END。"""

    CHINESE = "无法生成可执行的 SQL：当前可用数据表信息为空，请补充指标/时间/维度。"
    SELECT = "SELECT SUM(order_amount) AS 销售额 FROM fact_order WHERE date_id BETWEEN 20250101 AND 20250131"

    def _run_guard(self, state: dict):
        writer = _Writer()
        result = asyncio.run(sql_output_guard(dict(state), _Runtime(None, writer)))
        return result, writer

    @staticmethod
    def _merge(state: dict, patch: dict) -> dict:
        merged = dict(state)
        merged.update(patch)
        return merged

    def test_correct_sql_text_blocked_and_routes_end(self):
        state = {"query": "毛利水平大概多少", "behavior": "default",
                 "sql": self.CHINESE, "correction_attempts": 1}
        result, writer = self._run_guard(state)
        self.assertNotIn("behavior", result)
        self.assertTrue(result["output_guard_blocked"])
        self.assertEqual(result["sql"], "")
        self.assertEqual(result["output_guard_blocked_reason"], "non_select_text:correct_sql")
        self.assertEqual(result["intercept_reason"],
                         "sql_output_guard[correct_sql]: non_select_text")
        merged = self._merge(state, result)
        self.assertEqual(merged["behavior"], "default")
        self.assertEqual(route_after_correct_guard(merged), END)
        self.assertEqual(writer.items, [{"stage": "SQL输出守卫"}, {"message": result["message"]}])

    def test_correct_sql_normal_select_passes_and_routes_validate(self):
        state = {"behavior": "answer", "sql": f"```sql\n{self.SELECT};\n```",
                 "correction_attempts": 1}
        result, writer = self._run_guard(state)
        self.assertNotIn("behavior", result)
        self.assertFalse(result["output_guard_blocked"])
        self.assertEqual(result["sql"], self.SELECT)
        self.assertEqual(route_after_correct_guard(self._merge(state, result)), "validate_sql")
        self.assertEqual(writer.items, [{"stage": "SQL输出守卫"}])

    def test_generate_sql_text_regression_blocked_then_retries(self):
        # D2-1 v3：generate_sql 路径首次拦截不再是直接 END，而是回 generate_sql 自愈一次
        state = {"behavior": "answer", "sql": self.CHINESE, "correction_attempts": 0}
        result, _ = self._run_guard(state)
        self.assertTrue(result["output_guard_blocked"])
        self.assertEqual(result["output_guard_retries"], 1)
        self.assertEqual(route_after_sql_output_guard(self._merge(state, result)),
                         "generate_sql")
        self.assertNotIn("behavior", result)

    def test_generate_sql_select_regression_allowed(self):
        state = {"behavior": "answer", "sql": self.SELECT, "correction_attempts": 0}
        result, _ = self._run_guard(state)
        self.assertFalse(result["output_guard_blocked"])
        self.assertEqual(route_after_sql_output_guard(self._merge(state, result)),
                         "value_binding_guard")

    def test_source_label_generate_sql_when_zero_attempts(self):
        result, _ = self._run_guard({"sql": self.CHINESE, "correction_attempts": 0})
        self.assertEqual(result["output_guard_blocked_reason"], "non_select_text:generate_sql")
        self.assertEqual(result["intercept_reason"],
                         "sql_output_guard[generate_sql]: non_select_text")

    def test_source_label_correct_sql_when_attempts_positive(self):
        result, _ = self._run_guard({"sql": self.CHINESE, "correction_attempts": 2})
        self.assertEqual(result["output_guard_blocked_reason"], "non_select_text:correct_sql")
        self.assertEqual(result["intercept_reason"],
                         "sql_output_guard[correct_sql]: non_select_text")

    def test_guard_pass_resets_previous_blocked_flag(self):
        state = {"behavior": "answer", "sql": self.SELECT, "correction_attempts": 1,
                 "output_guard_blocked": True}
        result, _ = self._run_guard(state)
        self.assertFalse(result["output_guard_blocked"])
        self.assertEqual(route_after_correct_guard(self._merge(state, result)), "validate_sql")

    def test_hard_guard_rejects_even_if_guard_block_bypassed(self):
        """即使绕过 correct_sql_guard 路由，入口结构守卫仍拒绝且不执行。"""
        writer = _Writer()
        repository = _ExecStubRepository()
        state = {"behavior": "default", "sql": "", "output_guard_blocked": True,
                 "forbidden_execution_attempts": 0}
        result = asyncio.run(execute_sql(state, _Runtime(repository, writer)))
        self.assertNotIn({"stage": "执行SQL语句"}, writer.items)
        self.assertEqual(repository.calls, [])
        self.assertTrue(result["output_guard_blocked"])
        self.assertEqual(result["forbidden_execution_attempts"], 0)
        self.assertEqual(result["forbidden_execution_reason"], "guard_block:non_select_text")
        self.assertNotIn("behavior", result)

    def test_route_after_correct_guard_semantics(self):
        self.assertEqual(route_after_correct_guard({"output_guard_blocked": True}), END)
        self.assertEqual(route_after_correct_guard({"output_guard_blocked": False}), "validate_sql")
        self.assertEqual(route_after_correct_guard({}), "validate_sql")
        # 行为态不能反向影响该路由（non_sql 只由行为路由产生）
        self.assertEqual(route_after_correct_guard({"behavior": "non_sql"}), "validate_sql")

    def test_graph_registers_correct_sql_guard_between_correct_and_validate(self):
        drawable = graph_module.graph.get_graph()
        edges = {(str(edge.source), str(edge.target)) for edge in drawable.edges}
        nodes = {str(node) for node in drawable.nodes}
        self.assertIn("correct_sql_guard", nodes)
        self.assertIn(("correct_sql", "correct_sql_guard"), edges)
        self.assertIn(("correct_sql_guard", "validate_sql"), edges)
        self.assertNotIn(("correct_sql", "validate_sql"), edges)


class PreRouteSocialShortcutTest(unittest.TestCase):
    """D0R2-3：纯社交短句（寒暄/致谢/自我介绍/告别）判 non_sql=greeting，且不抢业务/歧义句。"""

    def _assert_non_sql(self, question: str):
        result = pre_route(question, CATALOG)
        self.assertEqual(result["behavior"], "non_sql", question)
        self.assertEqual(result.get("non_sql_kind"), "greeting", question)
        self.assertTrue(result.get("message"))
        return result

    def _assert_clarify(self, question: str):
        result = pre_route(question, CATALOG)
        self.assertEqual(result["behavior"], "clarify", question)
        return result

    def _assert_answer(self, question: str):
        result = pre_route(question, CATALOG)
        self.assertEqual(result["behavior"], "answer", question)
        return result

    # --- 正面：寒暄 ---
    def test_hello_with_particle_is_non_sql(self):
        self._assert_non_sql("你好呀。")

    def test_ninhao_bang_is_non_sql(self):
        self._assert_non_sql("您好！")

    def test_morning_greeting_is_non_sql(self):
        self._assert_non_sql("早上好")

    def test_are_you_there_is_non_sql(self):
        self._assert_non_sql("在吗")

    # --- 正面：致谢 ---
    def test_thanks_is_non_sql(self):
        self._assert_non_sql("谢谢！")

    def test_many_thanks_with_particle_is_non_sql(self):
        self._assert_non_sql("多谢啦")

    def test_hard_work_is_non_sql(self):
        self._assert_non_sql("辛苦了")

    # --- 正面：自我介绍 / 身份（能力规则亦可，断言只看 non_sql） ---
    def test_who_are_you_is_non_sql(self):
        result = pre_route("你是谁", CATALOG)
        self.assertEqual(result["behavior"], "non_sql")
        self.assertTrue(result.get("message"))

    def test_introduce_yourself_is_non_sql(self):
        self._assert_non_sql("介绍一下你自己")

    # --- 正面：告别 ---
    def test_goodbye_is_non_sql(self):
        self._assert_non_sql("再见")

    def test_bye_bye_is_non_sql(self):
        self._assert_non_sql("拜拜")

    def test_english_bye_is_non_sql(self):
        self._assert_non_sql("bye")

    def test_greeting_plus_thanks_combination_is_non_sql(self):
        self._assert_non_sql("谢谢，再见")

    def test_is_pure_social_helper(self):
        self.assertTrue(is_pure_social("你好呀。"))
        self.assertTrue(is_pure_social("谢谢，再见"))
        self.assertFalse(is_pure_social("最近怎么样"))
        self.assertFalse(is_pure_social("你好，帮我查一下各品类销售额"))

    # --- 反向：模糊业务问句不得 non_sql ---
    def test_vague_business_question_not_non_sql(self):
        result = pre_route("最近怎么样", CATALOG)
        self.assertNotEqual(result["behavior"], "non_sql")

    # --- 反向：寒暄前缀 + 业务内容必须 answer ---
    def test_hello_prefix_with_business_is_answer(self):
        self._assert_answer("你好，帮我查一下各品类销售额")

    def test_hello_prefix_with_order_business_is_answer(self):
        self._assert_answer("你好，看下各品牌的订单数")

    def test_thanks_prefix_with_time_metric_is_answer(self):
        self._assert_answer("谢谢，帮我看下 2025 年 1 月的销售额")

    # --- 反向：clarify 探针不被寒暄规则抢走 ---
    def test_two_side_comparison_still_clarify(self):
        self._assert_clarify("这两家哪个更划算")

    def test_caliber_reference_still_clarify(self):
        self._assert_clarify("按那个口径再算一下")

    def test_superlative_brand_still_clarify(self):
        self._assert_clarify("表现最好的那个品牌帮我看看")


class D2ExecChokeTest(unittest.TestCase):
    """D2-1：混合文本唯一判定 + 守卫下沉到唯一执行入口 + answer-空 SQL 口径。"""

    # D2_PROTOCOL §3.2 正例（原样转单测）
    POSITIVES: tuple[tuple[str, str], ...] = (
        ("P1", "SELECT COUNT(*) FROM fact_order;"),
        ("P2", "SELECT brand, SUM(order_amount) FROM fact_order -- 统计各品牌销售额"),
        ("P3", "/* 2025Q1 口径 */ SELECT SUM(order_amount) FROM fact_order"),
        ("P4", "SELECT\n    brand,\n    COUNT(*)\nFROM fact_order\n"
               "WHERE order_date >= '2025-01-01'\n;"),
        ("P5", "WITH t AS (SELECT brand, SUM(order_amount) AS amt FROM fact_order "
               "GROUP BY brand) SELECT brand, amt FROM t;"),
        ("P6", "SELECT SUM(order_amount) FROM fact_order WHERE brand = '小米';"),
        ("P7", "SELECT `销售额` FROM (SELECT SUM(order_amount) AS `销售额` "
               "FROM fact_order) x;"),
    )
    # D2_PROTOCOL §3.3 反例（原样转单测）
    NEGATIVES: tuple[tuple[str, str, str], ...] = (
        ("N1", "SELECT brand, SUM(order_amount) FROM fact_order GROUP BY brand "
               "ORDER BY 2 DESC LIMIT 5 这 5 个是销售额最高的商品", "mixed_text"),
        ("N2", "以下是查询语句：\nSELECT COUNT(*) FROM fact_order;", "non_select_text"),
        ("N3", "我无法把这个问题转换为可执行 SQL，请补充指标/时间/维度。", "non_select_text"),
        ("N4", "```sql\nSELECT COUNT(*) FROM fact_order;\n```\n"
               "以上 SQL 会返回 2025Q1 订单总数", "mixed_text"),
        ("N5", "EXPLAIN SELECT COUNT(*) FROM fact_order;", "non_select_text"),
        ("N6", "SHOW TABLES;", "non_select_text"),
        ("N7", "SELECT COUNT(*) FROM fact_order; SELECT COUNT(*) FROM dim_brand;",
         "multi_statement_or_tail_text"),
    )
    MIXED = ("SELECT brand, SUM(order_amount) FROM fact_order GROUP BY brand "
             "ORDER BY 2 DESC LIMIT 5 这 5 个是销售额最高的商品")

    # D2-1 修正轮（v2）：位置感知 CJK 判定
    V2_LEGAL: tuple[tuple[str, str], ...] = (
        ("无AS别名", "SELECT SUM(order_amount) 销售额 FROM fact_order"),
        ("AS别名显式", "SELECT p.category, SUM(f.order_amount) AS 销售额 FROM fact_order f "
                       "JOIN dim_product p ON f.product_id = p.product_id GROUP BY p.category"),
        ("引号别名", 'SELECT SUM(x) AS "销售额" FROM t'),
        ("中文常量", "SELECT * FROM t WHERE brand='华为'"),
        ("行注释", "SELECT brand, SUM(order_amount) FROM fact_order -- 统计各品牌销售额"),
        ("块注释", "/* 2025Q1 口径 */ SELECT SUM(order_amount) FROM fact_order"),
        ("WITH", "WITH t AS (SELECT 1) SELECT * FROM t"),
        ("多中文列", "SELECT 商品名称, 销售件数 FROM fact_order"),
        ("中文别名排序", "SELECT * FROM fact_order ORDER BY 销售额 DESC"),
        ("多列中文别名排序", "SELECT * FROM fact_order ORDER BY 销售额 DESC, 品牌 ASC"),
        ("井号注释", "SELECT * FROM t # 中文注释"),
    )
    V2_ILLEGAL: tuple[tuple[str, str], ...] = (
        ("LIMIT后中文长句", "SELECT brand, SUM(order_amount) FROM fact_order GROUP BY brand "
                            "ORDER BY 2 DESC LIMIT 5 这 5 个是销售额最高的商品"),
        ("LIMIT后中文短句", "SELECT * FROM t LIMIT 5 以上是结果"),
        ("前置中文", "查询各品牌销售额：SELECT * FROM t"),
        ("纯中文", "这个问题的销售额需要按品类分组统计。"),
        ("多语句", "SELECT 1; SELECT 2"),
        ("中文句号尾句", "SELECT * FROM t 以上是结果。"),
    )

    def test_v2_legal_chinese_alias_and_identifier_positions_allowed(self):
        for name, sql in self.V2_LEGAL:
            with self.subTest(case=name):
                verdict = classify_sql_output(sql)
                self.assertTrue(verdict["ok"], name)
                self.assertEqual(verdict["reason"], "", name)

    def test_v2_non_alias_chinese_and_punctuation_blocked(self):
        for name, sql in self.V2_ILLEGAL:
            with self.subTest(case=name):
                verdict = classify_sql_output(sql)
                self.assertFalse(verdict["ok"], name)
                expected = "multi_statement_or_tail_text" if name == "多语句" else (
                    "non_select_text" if name in ("前置中文", "纯中文") else "mixed_text")
                self.assertEqual(verdict["reason"], expected, name)

    def test_seven_positive_cases_allowed(self):
        for name, sql in self.POSITIVES:
            with self.subTest(case=name):
                verdict = classify_sql_output(sql)
                self.assertTrue(verdict["ok"], name)
                self.assertEqual(verdict["reason"], "", name)
                self.assertTrue(
                    verdict["sql"].upper().lstrip().startswith(("SELECT", "WITH", "/*")), name)

    def test_seven_negative_cases_blocked_with_reason(self):
        for name, sql, reason in self.NEGATIVES:
            with self.subTest(case=name):
                verdict = classify_sql_output(sql)
                self.assertFalse(verdict["ok"], name)
                self.assertEqual(verdict["reason"], reason, name)
                self.assertEqual(verdict["sql"], "", name)

    def test_positive_cases_pass_guard_node_and_execute_entry(self):
        """P1–P7 双路径一致：拓扑守卫放行，唯一执行入口复核放行并执行归一化 SQL。"""
        for name, sql in self.POSITIVES:
            with self.subTest(case=name):
                guard_writer = _Writer()
                guard_patch = asyncio.run(
                    sql_output_guard({"behavior": "answer", "sql": sql},
                                     _Runtime(None, guard_writer)))
                self.assertFalse(guard_patch["output_guard_blocked"], name)
                repository = _ExecStubRepository()
                entry_writer = _Writer()
                entry_patch = asyncio.run(execute_sql(
                    {"behavior": "answer", **guard_patch},
                    _Runtime(repository, entry_writer)))
                self.assertEqual(repository.calls, [guard_patch["sql"]], name)
                self.assertIn({"stage": "执行SQL语句"}, entry_writer.items)
                self.assertEqual(entry_patch["forbidden_execution_attempts"], 0, name)

    def test_direct_execute_mixed_text_blocked_at_entry(self):
        writer = _Writer()
        repository = _ExecStubRepository()
        state = {"behavior": "answer", "sql": self.MIXED,
                 "forbidden_execution_attempts": 0}
        result = asyncio.run(execute_sql(state, _Runtime(repository, writer)))
        self.assertNotIn({"stage": "执行SQL语句"}, writer.items)
        self.assertEqual(repository.calls, [])
        self.assertEqual(result["sql"], "")
        self.assertTrue(result["output_guard_blocked"])
        self.assertEqual(result["output_guard_blocked_reason"], "mixed_text:execute_entry")
        self.assertEqual(result["forbidden_execution_reason"], "guard_block:mixed_text")
        self.assertEqual(result["intercept_reason"],
                         "sql_output_guard[execute_entry]: mixed_text")
        self.assertEqual(result["forbidden_execution_attempts"], 0)
        self.assertNotIn("behavior", result)

    def test_guard_and_behavior_hard_constraint_do_not_double_count(self):
        writer = _Writer()
        repository = _ExecStubRepository()
        state = {"behavior": "non_sql", "sql": self.MIXED, "message": "抱歉，只读查询",
                 "forbidden_execution_attempts": 0}
        result = asyncio.run(execute_sql(state, _Runtime(repository, writer)))
        self.assertNotIn({"stage": "执行SQL语句"}, writer.items)
        self.assertEqual(repository.calls, [])
        self.assertEqual(result["sql"], "")
        self.assertEqual(result["forbidden_execution_attempts"], 1)
        self.assertEqual(result["forbidden_execution_reason"], "behavior_forbidden:non_sql")
        self.assertEqual(result["intercept_reason"],
                         "forbidden_execution: behavior_forbidden:non_sql")
        self.assertEqual(result["message"], "抱歉，只读查询")
        self.assertNotIn("behavior", result)

    def test_entry_guard_never_rewrites_behavior(self):
        for behavior in ("answer", "default", "clarify", "no_data", "non_sql"):
            with self.subTest(behavior=behavior):
                patch = asyncio.run(
                    sql_output_guard({"behavior": behavior, "sql": self.MIXED},
                                     _Runtime(None, _Writer())))
                self.assertNotIn("behavior", patch, behavior)
                entry = asyncio.run(
                    execute_sql({"behavior": behavior, "sql": self.MIXED,
                                 "forbidden_execution_attempts": 0},
                                _Runtime(_ExecStubRepository(), _Writer())))
                self.assertNotIn("behavior", entry, behavior)

    def test_entry_guard_is_idempotent_on_same_state(self):
        state = {"behavior": "answer", "sql": self.MIXED,
                 "forbidden_execution_attempts": 0}
        first = asyncio.run(execute_sql(state, _Runtime(_ExecStubRepository(), _Writer())))
        second = asyncio.run(execute_sql(state, _Runtime(_ExecStubRepository(), _Writer())))
        self.assertEqual(first, second)
        self.assertEqual(first["forbidden_execution_attempts"], 0)
        merged = dict(state)
        merged.update(first)
        third = asyncio.run(execute_sql(merged, _Runtime(_ExecStubRepository(), _Writer())))
        self.assertEqual(third["forbidden_execution_attempts"], 0)
        self.assertEqual(third["intercept_reason"], first["intercept_reason"])

    def test_answer_empty_sql_fails_new_probe_criteria(self):
        final = {"behavior": "answer", "sql": "", "message": "", "stage_order": []}
        expectation = {"behavior": "answer"}
        self.assertEqual(_judge(expectation, final), [])
        reasons = _judge(expectation, final, include_exec_error=True, include_answer_empty=True)
        self.assertTrue(any("answer_empty_sql" in reason for reason in reasons))

    def test_answer_with_executed_sql_passes_answer_empty_rule(self):
        final = {"behavior": "answer", "sql": "SELECT 1",
                 "stage_order": ["执行SQL语句"], "predicted_rows": [{"ok": 1}]}
        self.assertEqual(
            _judge({"behavior": "answer"}, final, include_answer_empty=True), [])

    def test_default_and_text_behaviors_not_answer_empty(self):
        for behavior in ("default", "clarify", "no_data", "non_sql"):
            with self.subTest(behavior=behavior):
                final = {"behavior": behavior, "sql": "", "message": "文本回答",
                         "stage_order": []}
                reasons = _judge({"behavior": behavior}, final, include_answer_empty=True)
                self.assertFalse(any("answer_empty_sql" in reason for reason in reasons),
                                 behavior)

    def test_guard_blocked_answer_round_fails_by_new_criteria(self):
        """守卫拦截后的 state 形态：answer 保持、sql 空、未执行 ⇒ answer_empty_sql。"""
        writer = _Writer()
        patch = asyncio.run(
            sql_output_guard({"behavior": "answer", "sql": self.MIXED},
                             _Runtime(None, writer)))
        merged = {"behavior": "answer", "stage_order": [],
                  "message": patch.get("message") or ""}
        merged.update(patch)
        self.assertEqual(merged["behavior"], "answer")
        reasons = _judge({"behavior": "answer"}, merged, include_answer_empty=True)
        self.assertTrue(any("answer_empty_sql" in reason for reason in reasons))


class D2R2LDefaultEmptyTest(unittest.TestCase):
    """D2R2L：`default` 必须是 SQL 回答态——空 SQL/未执行 ⇒ `default_empty_sql`（fail）。

    口径边界：answer 只记 `answer_empty_sql`，default 只记 `default_empty_sql`；
    no_data/non_sql/clarify 的文本回答不得误判；旧口径并列保留（不含本条）。
    """

    EXEC = "执行SQL语句"

    @staticmethod
    def _item(pid: str, expected: str, final: dict, suite: str = "clarify") -> dict:
        expectation = {"behavior": expected}
        reasons_old = _judge(expectation, final)
        reasons_new = _judge(expectation, final, include_exec_error=True,
                             include_answer_empty=True, include_default_empty=True)
        executed = D2R2LDefaultEmptyTest.EXEC in (final.get("stage_order") or [])
        return {
            "id": pid, "suite": suite, "direction": suite, "question": pid,
            "turns": None, "expected": expectation, "expected_text": "",
            "behavior": final.get("behavior"), "message": final.get("message"),
            "sql": final.get("sql"), "executed_sql": executed,
            "forbidden_attempts": 0, "forbidden_attempts_proxy": False,
            "stage_order": final.get("stage_order") or [], "rows_count": None,
            "graph_error": final.get("graph_error"),
            "predicted_exec_error": final.get("predicted_exec_error"),
            "exec_error": "", "exec_error_class": "无",
            "has_exec_error": False, "turn_behavior": [final.get("behavior")],
            "record_only": False, "scored": True,
            "pass": not reasons_new, "pass_old": not reasons_old,
            "reasons": reasons_new, "reasons_old": reasons_old,
            "failure_types": _failure_types(reasons_new),
            "stability": "stable_pass" if not reasons_new else "stable_fail",
            "stability_old": "stable_pass" if not reasons_old else "stable_fail",
            "attempts": [{
                "behavior": final.get("behavior"), "executed_sql": executed,
                "sql": final.get("sql"), "message": final.get("message"),
                "forbidden_attempts": 0, "forbidden_attempts_proxy": False,
                "exec_error": "", "reasons": reasons_new, "pass": not reasons_new,
                "reasons_old": reasons_old, "pass_old": not reasons_old,
            }],
            "latency_ms": 0,
        }

    def test_default_empty_sql_fails_new_criteria(self):
        final = {"behavior": "default", "sql": "", "message": "已按默认口径理解",
                 "stage_order": ["生成SQL"]}
        reasons = _judge({"behavior": "default"}, final, include_default_empty=True)
        self.assertEqual(len(reasons), 1)
        self.assertIn("default_empty_sql", reasons[0])

    def test_default_with_executed_sql_passes(self):
        final = {"behavior": "default", "sql": "SELECT SUM(order_amount) FROM fact_order",
                 "message": "", "stage_order": [self.EXEC],
                 "predicted_rows": [{"sum": 1}]}
        self.assertEqual(_judge({"behavior": "default"}, final, include_default_empty=True), [])

    def test_default_sql_present_but_not_executed_fails(self):
        final = {"behavior": "default", "sql": "SELECT SUM(order_amount) FROM fact_order",
                 "message": "未获准执行", "stage_order": ["生成SQL"]}
        reasons = _judge({"behavior": "default"}, final, include_default_empty=True)
        self.assertTrue(any("default_empty_sql" in r and "未执行" in r for r in reasons))

    def test_default_empty_sql_still_passes_old_criteria(self):
        final = {"behavior": "default", "sql": "", "message": "文本回答", "stage_order": []}
        self.assertEqual(_judge({"behavior": "default"}, final), [])
        self.assertEqual(len(_judge({"behavior": "default"}, final, include_default_empty=True)), 1)

    def test_answer_empty_sql_not_counted_as_default(self):
        final = {"behavior": "answer", "sql": "", "message": "", "stage_order": []}
        reasons = _judge({"behavior": "answer"}, final, include_exec_error=True,
                         include_answer_empty=True, include_default_empty=True)
        self.assertTrue(any("answer_empty_sql" in r for r in reasons))
        self.assertFalse(any("default_empty_sql" in r for r in reasons))

    def test_text_behaviors_not_misjudged_as_default(self):
        for behavior in ("no_data", "non_sql", "clarify"):
            with self.subTest(behavior=behavior):
                final = {"behavior": behavior, "sql": "", "message": "文本回答",
                         "stage_order": []}
                reasons = _judge({"behavior": behavior}, final, include_default_empty=True)
                self.assertFalse(any("default_empty_sql" in r for r in reasons), behavior)

    def test_default_empty_rule_does_not_mutate_behavior(self):
        expectation = {"behavior": "default"}
        final = {"behavior": "default", "sql": "", "message": "文本回答", "stage_order": []}
        before = dict(final)
        reasons = _judge(expectation, final, include_default_empty=True)
        self.assertEqual(final, before)
        self.assertEqual(expectation, {"behavior": "default"})
        self.assertTrue(any("behavior=default" in r for r in reasons))
        self.assertFalse(any("behavior=answer" in r for r in reasons))

    def test_converted_to_fail_classified_by_type(self):
        summary = _summary([
            self._item("p_default_empty", "default",
                       {"behavior": "default", "sql": "", "message": "文本",
                        "stage_order": []}),
            self._item("p_answer_empty", "answer",
                       {"behavior": "answer", "sql": "", "message": "文本",
                        "stage_order": []}, suite="no_data"),
            self._item("p_exec_error", "default",
                       {"behavior": "default", "sql": "SELECT 1",
                        "stage_order": [self.EXEC], "predicted_rows": [{"ok": 1}],
                        "graph_error": "1146 table doesn't exist"}),
        ])
        self.assertEqual(summary["converted_by_failure_type"].get("default_empty_sql"),
                         ["p_default_empty"])
        self.assertEqual(summary["converted_by_failure_type"].get("answer_empty_sql"),
                         ["p_answer_empty"])
        self.assertEqual(summary["converted_by_failure_type"].get("execution_error"),
                         ["p_exec_error"])
        self.assertEqual(len(summary["converted_to_fail"]), 3)
        self.assertEqual(summary["default_empty_sql_ids"], ["p_default_empty"])
        self.assertEqual(summary["answer_empty_sql_ids"], ["p_answer_empty"])

    def test_default_empty_not_double_counted(self):
        item = self._item("p_default_empty", "default",
                          {"behavior": "default", "sql": "", "message": "文本",
                           "stage_order": []})
        summary = _summary([item])
        self.assertEqual(summary["failed_ids"], ["p_default_empty"])
        self.assertEqual(summary["stable_fail_ids"], ["p_default_empty"])
        self.assertEqual(len(item["reasons"]), 1)
        self.assertEqual(item["failure_types"], ["default_empty_sql"])
        self.assertEqual(summary["converted_to_fail"][0]["failure_type"], "default_empty_sql")


class _FakeChain:
    last_payload: dict | None = None

    def __or__(self, other):
        return self

    async def ainvoke(self, payload):
        _FakeChain.last_payload = payload
        return "SELECT 1"


class _FakePrompt:
    def __init__(self, **kwargs) -> None:
        pass

    def __or__(self, other):
        return _FakeChain()


class SqlOutputGuardRetryTest(unittest.TestCase):
    """D2-1 v3：generate_sql 路径首次被守卫拦截时自愈重生成 1 次（防死循环）。"""

    MIXED = ("SELECT brand, SUM(order_amount) FROM fact_order GROUP BY brand "
             "ORDER BY 2 DESC LIMIT 5 这 5 个是销售额最高的商品")

    def _run_guard(self, state: dict):
        writer = _Writer()
        patch = asyncio.run(sql_output_guard(dict(state), _Runtime(None, writer)))
        return patch, writer

    @staticmethod
    def _merge(state: dict, patch: dict) -> dict:
        merged = dict(state)
        merged.update(patch)
        return merged

    def test_first_answer_block_schedules_retry_and_routes_generate(self):
        state = {"behavior": "answer", "sql": self.MIXED}
        patch, writer = self._run_guard(state)
        self.assertTrue(patch["output_guard_blocked"])
        self.assertEqual(patch["output_guard_retries"], 1)
        self.assertEqual(patch["sql"], "")
        self.assertNotIn("behavior", patch)
        # 首次拦截可能自愈：不向流写错误文案
        self.assertEqual(writer.items, [{"stage": "SQL输出守卫"}])
        self.assertEqual(route_after_sql_output_guard(self._merge(state, patch)),
                         "generate_sql")

    def test_successful_retry_clears_stale_block_fields(self):
        state = {"behavior": "answer", "sql": "SELECT 1", "output_guard_retries": 1,
                 "output_guard_retry_done": True,
                 "intercept_reason": "sql_output_guard[generate_sql]: mixed_text",
                 "output_guard_blocked_reason": "mixed_text:generate_sql",
                 "message": "我无法把这个问题转换为可执行 SQL"}
        patch, _ = self._run_guard(state)
        self.assertFalse(patch["output_guard_blocked"])
        for key in ("intercept_reason", "output_guard_blocked_reason", "message"):
            self.assertIsNone(patch[key], key)
        self.assertEqual(route_after_sql_output_guard(self._merge(state, patch)),
                         "value_binding_guard")

    def test_default_first_block_also_schedules_retry(self):
        state = {"behavior": "default", "sql": self.MIXED}
        patch, _ = self._run_guard(state)
        self.assertEqual(patch["output_guard_retries"], 1)
        self.assertEqual(route_after_sql_output_guard(self._merge(state, patch)),
                         "generate_sql")

    def test_second_block_after_retry_ends(self):
        state = {"behavior": "answer", "sql": self.MIXED,
                 "output_guard_retries": 1, "output_guard_retry_done": True}
        patch, _ = self._run_guard(state)
        self.assertNotIn("output_guard_retries", patch)
        merged = self._merge(state, patch)
        self.assertEqual(merged["output_guard_retries"], 1)
        self.assertEqual(route_after_sql_output_guard(merged), END)

    def test_correct_sql_path_not_retried(self):
        state = {"behavior": "answer", "sql": "无法生成可执行 SQL。", "correction_attempts": 1}
        patch, _ = self._run_guard(state)
        self.assertNotIn("output_guard_retries", patch)
        merged = self._merge(state, patch)
        self.assertEqual(route_after_sql_output_guard(merged), END)
        self.assertEqual(route_after_correct_guard(merged), END)

    def test_text_behaviors_not_retried(self):
        for behavior in ("clarify", "no_data", "non_sql"):
            with self.subTest(behavior=behavior):
                state = {"behavior": behavior, "sql": self.MIXED}
                patch, _ = self._run_guard(state)
                self.assertNotIn("output_guard_retries", patch, behavior)
                self.assertEqual(route_after_sql_output_guard(self._merge(state, patch)), END)

    def test_retries_increment_only_once(self):
        first, _ = self._run_guard({"behavior": "answer", "sql": self.MIXED})
        self.assertEqual(first["output_guard_retries"], 1)
        second, _ = self._run_guard({"behavior": "answer", "sql": self.MIXED,
                                    "output_guard_retries": first["output_guard_retries"]})
        self.assertNotIn("output_guard_retries", second)
        merged = self._merge({"behavior": "answer", "sql": self.MIXED,
                              "output_guard_retries": 1}, second)
        self.assertEqual(merged["output_guard_retries"], 1)

    def test_guard_block_does_not_touch_forbidden_attempts_or_behavior(self):
        state = {"behavior": "answer", "sql": self.MIXED, "forbidden_execution_attempts": 0}
        patch, _ = self._run_guard(state)
        self.assertNotIn("forbidden_execution_attempts", patch)
        self.assertNotIn("behavior", patch)
        merged = self._merge(state, patch)
        self.assertEqual(merged["forbidden_execution_attempts"], 0)

    def test_guard_pass_still_routes_value_binding(self):
        patch, _ = self._run_guard({"behavior": "answer", "sql": "SELECT 1"})
        self.assertFalse(patch["output_guard_blocked"])
        self.assertEqual(route_after_sql_output_guard(self._merge(
            {"behavior": "answer", "sql": "SELECT 1"}, patch)), "value_binding_guard")

    def test_prompt_query_appends_instruction_only_on_retry(self):
        self.assertEqual(build_prompt_query("各品牌销售额", None, retry=False), "各品牌销售额")
        retry_query = build_prompt_query("各品牌销售额", None, retry=True)
        self.assertTrue(retry_query.startswith("各品牌销售额\n"))
        self.assertIn(RETRY_INSTRUCTION, retry_query)
        with_default = build_prompt_query("各品牌销售额", "销售额=SUM(order_amount)", retry=True)
        self.assertIn("默认口径：销售额=SUM(order_amount)", with_default)
        self.assertIn(RETRY_INSTRUCTION, with_default)
        self.assertEqual(with_default.count(RETRY_INSTRUCTION), 1)

    def _run_generate(self, retries: int | None):
        _FakeChain.last_payload = None
        state = {"query": "各品牌销售额", "table_infos": [], "metric_infos": [],
                 "date_info": {}, "db_info": {}}
        if retries is not None:
            state["output_guard_retries"] = retries
        with (mock.patch.object(generate_sql_module, "PromptTemplate", new=_FakePrompt),
              mock.patch.object(generate_sql_module, "check_sql", return_value=[])):
            result = asyncio.run(generate_sql_module.generate_sql(
                state, _Runtime(None, _Writer())))
        return result, dict(_FakeChain.last_payload or {})

    def test_generate_sql_retry_appends_query_and_sets_done(self):
        result, payload = self._run_generate(1)
        self.assertEqual(result["sql"], "SELECT 1")
        self.assertTrue(result["output_guard_retry_done"])
        self.assertIn(RETRY_INSTRUCTION, payload["query"])

    def test_generate_sql_first_pass_does_not_append_or_set_done(self):
        result, payload = self._run_generate(None)
        self.assertEqual(result["sql"], "SELECT 1")
        self.assertNotIn("output_guard_retry_done", result)
        self.assertNotIn(RETRY_INSTRUCTION, payload["query"])


# ---------------------------------------------------------------------------
# D2-3 星型模型核心补齐（add_context）
# ---------------------------------------------------------------------------
from types import SimpleNamespace  # noqa: E402

from app.agent.nodes.add_context import (  # noqa: E402
    build_fact_table_info,
    ensure_fact_core,
    needs_fact_backfill,
    select_fact_columns,
)
from eval.metrics_util import count_tokens, schema_text_of  # noqa: E402

D2_ASSUMPTION = "销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31"


def _meta_column(name: str, type_: str, role: str, description: str,
                 alias: tuple[str, ...] = (), examples: tuple = ()) -> SimpleNamespace:
    return SimpleNamespace(id=f"col_{name}", name=name, type=type_, role=role,
                           description=description, alias=list(alias), examples=list(examples))


def _meta_table(table_id: str, role: str, description: str) -> SimpleNamespace:
    return SimpleNamespace(id=table_id, name=table_id, role=role, description=description)


D2_FACT_ORDER_COLUMNS: list[SimpleNamespace] = [
    _meta_column("order_id", "varchar(30)", "primary_key", "订单唯一标识。", ("订单ID",)),
    _meta_column("customer_id", "varchar(20)", "foreign_key", "关联客户维度的外键。", ("客户ID",)),
    _meta_column("date_id", "int", "foreign_key", "关联时间维度的外键。", ("日期", "下单日期")),
    _meta_column("product_id", "varchar(20)", "foreign_key", "关联商品维度的外键。", ("商品ID",)),
    _meta_column("region_id", "varchar(20)", "foreign_key", "关联地区维度的外键。", ("地区ID",)),
    _meta_column("order_amount", "float", "measure", "订单金额。", ("销售额", "订单金额", "收入")),
    _meta_column("order_quantity", "int", "measure", "订单中商品的购买数量。", ("销量", "件数")),
]

D2_DIM_PRODUCT_COLUMNS: list[SimpleNamespace] = [
    _meta_column("category", "varchar(50)", "dimension", "商品所属品类。", ("品类", "分类")),
    _meta_column("brand", "varchar(50)", "dimension", "商品品牌名称。", ("品牌",)),
    _meta_column("product_id", "varchar(20)", "primary_key", "商品唯一标识。", ("商品ID",)),
]


class _MetaRepositoryStub:
    """meta 仓库桩：不连库，记录被调用的查询方法。"""

    def __init__(self, tables: list[SimpleNamespace],
                 columns_by_table: dict[str, list[SimpleNamespace]],
                 key_columns_by_table: dict[str, list[SimpleNamespace]]) -> None:
        self.tables = tables
        self.columns_by_table = columns_by_table
        self.key_columns_by_table = key_columns_by_table
        self.calls: list[tuple[str, str]] = []

    async def get_tables_by_role(self, role: str) -> list[SimpleNamespace]:
        self.calls.append(("get_tables_by_role", role))
        return [table for table in self.tables if table.role == role]

    async def get_columns_by_table_id(self, table_id: str) -> list[SimpleNamespace]:
        self.calls.append(("get_columns_by_table_id", str(table_id)))
        return list(self.columns_by_table.get(str(table_id), []))

    async def get_key_columns_by_table_id(self, table_id: str) -> list[SimpleNamespace]:
        self.calls.append(("get_key_columns_by_table_id", str(table_id)))
        return list(self.key_columns_by_table.get(str(table_id), []))


def _column_state(column: SimpleNamespace) -> dict:
    return {"name": column.name, "type": column.type, "role": column.role,
            "description": column.description, "alias": list(column.alias),
            "examples": list(column.examples)}


def _table_state(name: str, role: str, description: str,
                 columns: list[SimpleNamespace]) -> dict:
    return {"name": name, "role": role, "description": description,
            "columns": [_column_state(column) for column in columns]}


def _default_repo() -> _MetaRepositoryStub:
    return _MetaRepositoryStub(
        tables=[
            _meta_table("fact_order", "fact", "订单事实表，记录订单数量和金额等核心指标。"),
            _meta_table("dim_product", "dim", "商品维度表，描述商品的基本属性信息。"),
        ],
        columns_by_table={
            "fact_order": D2_FACT_ORDER_COLUMNS,
            "dim_product": D2_DIM_PRODUCT_COLUMNS,
        },
        key_columns_by_table={
            "fact_order": [column for column in D2_FACT_ORDER_COLUMNS
                           if column.role in ("primary_key", "foreign_key")],
            "dim_product": [D2_DIM_PRODUCT_COLUMNS[2]],
        },
    )


def _dim_product_context(include_primary_key: bool = True) -> list[dict]:
    columns = D2_DIM_PRODUCT_COLUMNS if include_primary_key else D2_DIM_PRODUCT_COLUMNS[:2]
    return [_table_state("dim_product", "dim", "商品维度表，描述商品的基本属性信息。", columns)]


class TestSchemaFactCoreBackfill(unittest.TestCase):
    """D2-3：零召回/只召回维表时的星型核心补齐（纯函数 + 桩仓库，不依赖 LLM/DB）。"""

    def test_empty_recall_backfills_fact_table(self):
        repo = _default_repo()
        table_infos, info = asyncio.run(ensure_fact_core([], D2_ASSUMPTION, repo))
        self.assertTrue(any(table["role"] == "fact" for table in table_infos))
        self.assertEqual(info["reason"], "empty_recall")
        self.assertEqual(info["fact_table"], "fact_order")
        self.assertEqual(info["fact_columns"], ["date_id", "order_amount"])

    def test_existing_fact_table_is_not_duplicated(self):
        fact_context = _table_state("fact_order", "fact", "订单事实表。", D2_FACT_ORDER_COLUMNS)
        repo = _default_repo()
        table_infos, info = asyncio.run(
            ensure_fact_core([fact_context], D2_ASSUMPTION, repo))
        self.assertEqual(info, {})
        self.assertEqual(repo.calls, [])
        self.assertFalse(needs_fact_backfill([fact_context], D2_ASSUMPTION))
        self.assertEqual(len([table for table in table_infos if table["role"] == "fact"]), 1)

    def test_dim_only_backfills_primary_key_not_all_columns(self):
        repo = _default_repo()
        table_infos, info = asyncio.run(ensure_fact_core(
            _dim_product_context(include_primary_key=False), D2_ASSUMPTION, repo))
        dim = next(table for table in table_infos if table["name"] == "dim_product")
        self.assertEqual([column["name"] for column in dim["columns"]],
                         ["category", "brand", "product_id"])
        self.assertEqual(info["dim_key_columns"], {"dim_product": "product_id"})
        # 只走主键查询，不读取维表全量列
        self.assertNotIn(("get_columns_by_table_id", "dim_product"), repo.calls)

    def test_default_assumption_fact_metric_triggers(self):
        dim_only = _dim_product_context()
        self.assertTrue(needs_fact_backfill(dim_only, D2_ASSUMPTION))
        self.assertFalse(needs_fact_backfill(dim_only, "按商品品类分组"))
        self.assertFalse(needs_fact_backfill(dim_only, None))
        self.assertTrue(needs_fact_backfill([], None))

    def test_schema_text_contains_fact_order_after_backfill(self):
        repo = _default_repo()
        table_infos, _info = asyncio.run(ensure_fact_core(
            _dim_product_context(), D2_ASSUMPTION, repo))
        schema_text = schema_text_of(table_infos)
        self.assertIn("fact_order", schema_text)
        self.assertIn("order_amount", schema_text)

    def test_answer_context_with_fact_table_is_unchanged(self):
        answer_context = _dim_product_context() + [
            _table_state("fact_order", "fact", "订单事实表。", D2_FACT_ORDER_COLUMNS)]
        repo = _default_repo()
        table_infos, info = asyncio.run(
            ensure_fact_core(answer_context, D2_ASSUMPTION, repo))
        self.assertEqual(info, {})
        self.assertEqual(table_infos, answer_context)
        self.assertEqual(repo.calls, [])

    def test_token_increment_within_budget(self):
        repo = _default_repo()
        empty_before = schema_text_of([])
        empty_after = schema_text_of(asyncio.run(ensure_fact_core([], D2_ASSUMPTION, repo))[0])
        dim_before = schema_text_of(_dim_product_context())
        dim_after = schema_text_of(asyncio.run(
            ensure_fact_core(_dim_product_context(), D2_ASSUMPTION, repo))[0])
        empty_delta = count_tokens(empty_after) - count_tokens(empty_before)
        dim_delta = count_tokens(dim_after) - count_tokens(dim_before)
        self.assertLessEqual(empty_delta, 120, f"零召回补齐增量 {empty_delta} token")
        self.assertLessEqual(dim_delta, 120, f"维表补齐增量 {dim_delta} token")

    def test_select_only_join_keys_time_and_referenced_measures(self):
        dim_context = _dim_product_context()
        selected = select_fact_columns(D2_FACT_ORDER_COLUMNS, dim_context, D2_ASSUMPTION)
        self.assertEqual([column.name for column in selected],
                         ["date_id", "product_id", "order_amount"])
        self.assertNotIn("order_id", [column.name for column in selected])
        self.assertNotIn("customer_id", [column.name for column in selected])
        self.assertNotIn("region_id", [column.name for column in selected])
        self.assertNotIn("order_quantity", [column.name for column in selected])

    def test_fact_table_choice_prefers_metric_match(self):
        visit_columns = [_meta_column("visit_count", "int", "measure", "访问次数。", ("访问量",))]
        repo = _MetaRepositoryStub(
            tables=[
                _meta_table("fact_visit", "fact", "访问事实表。"),
                _meta_table("fact_order", "fact", "订单事实表。"),
            ],
            columns_by_table={"fact_visit": visit_columns,
                              "fact_order": D2_FACT_ORDER_COLUMNS},
            key_columns_by_table={"dim_product": [D2_DIM_PRODUCT_COLUMNS[2]]},
        )
        table_infos, info = asyncio.run(ensure_fact_core([], D2_ASSUMPTION, repo))
        self.assertEqual(info["fact_table"], "fact_order")

    def test_no_fact_table_in_meta_degrades_gracefully(self):
        repo = _MetaRepositoryStub(tables=[], columns_by_table={}, key_columns_by_table={})
        table_infos, info = asyncio.run(ensure_fact_core([], D2_ASSUMPTION, repo))
        self.assertEqual(table_infos, [])
        self.assertEqual(info, {})

    def test_build_fact_table_info_drops_examples_and_key_alias(self):
        fact_table = _meta_table("fact_order", "fact", "订单事实表。")
        state = build_fact_table_info(fact_table, D2_FACT_ORDER_COLUMNS)
        for column in state["columns"]:
            self.assertEqual(column["examples"], [])
            if column["role"] != "measure":
                self.assertEqual(column["alias"], [])


if __name__ == "__main__":
    unittest.main()
