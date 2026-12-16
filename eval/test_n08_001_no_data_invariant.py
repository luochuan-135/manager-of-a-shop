"""N08-001 regression: general product-reference probe + no_data evidence hard invariant."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent.graph import (  # noqa: E402
    route_after_behavior, route_after_no_data_check, route_after_value_binding, route_after_validate,
)
from app.agent.nodes import sql_value_binding_guard as guard_module  # noqa: E402
from app.agent.nodes.behavior_router import pre_route  # noqa: E402
from app.agent.nodes.execute_sql import execute_sql  # noqa: E402
from app.agent.nodes.no_data_check import no_data_check  # noqa: E402
from app.agent.nodes.sql_value_binding_guard import sql_value_binding_guard  # noqa: E402
from langgraph.constants import END  # noqa: E402

CATALOG = {
    "brand": ["苹果", "华为"],
    "category": ["手机数码", "家用电器"],
    "member_level": ["黄金"],
    "province": ["广东省"],
    "region_name": ["华南"],
    "customer_name": ["李伟"],
    "product_name": ["iPhone 15 Pro", "美的空调 KFR-35GW"],
}


class _Writer:
    def __init__(self):
        self.items = []

    def __call__(self, item):
        self.items.append(item)


class _Runtime:
    def __init__(self, repository, writer):
        self.context = {"dw_mysql_repository": repository}
        self.stream_writer = writer


class _StubRepository:
    def __init__(self, existing=()):
        self.existing = set(existing)
        self.calls = []

    async def dimension_value_exists_any(self, value):
        return sorted({hint for hint, item in self.existing if item.lower() == value.lower()})

    async def execute_sql(self, sql):
        self.calls.append(sql)
        return [{"ok": 1}]


def test_product_reference_phrase_generalizes_to_value_probe():
    for query, expected in (
        ("小米 14 这款商品 2025 年第一季度的订单金额是多少？", "小米 14"),
        ("星云 X1 这个产品 2025 年第一季度的销量是多少", "星云 X1"),
        ("我要看星云 X2 这种商品在 2025 年第一季度的订单金额", "星云 X2"),
    ):
        result = pre_route(query, CATALOG)
        assert result is not None and result["behavior"] == "needs_value_check", query
        assert result["value_probe"] == {"column_hint": "product_name", "value": expected}


def test_generic_product_words_do_not_become_value_probe():
    for query in ("手机数码这个品类下有哪些商品？", "买过手机数码类商品的客户都有谁？",
                  "这个商品卖得怎么样", "哪些商品的销售额最高？"):
        result = pre_route(query, CATALOG)
        assert result is not None
        assert result.get("value_probe") is None, query
        assert result["behavior"] != "needs_value_check", query


def test_known_product_reference_stays_known_not_value_probe():
    result = pre_route("iPhone 15 Pro 这个产品 2025 年第一季度的销量是多少？", CATALOG)
    assert result is not None and result["behavior"] != "needs_value_check"
    assert result.get("value_probe") is None


def test_project_probe_missing_value_returns_no_data_and_reason_without_sql():
    probe = pre_route("小米 14 这款商品 2025 年第一季度的订单金额是多少？", CATALOG)["value_probe"]
    writer = _Writer()
    repo = _StubRepository(existing={("product_name", "iPhone 15 Pro")})
    result = asyncio.run(no_data_check(
        {"behavior": "needs_value_check", "value_probe": probe, "entity_candidates": []},
        _Runtime(repo, writer)))
    assert result["behavior"] == "no_data"
    assert "小米 14" in result["message"]
    assert result["no_data_reason"] == result["message"]
    assert result["sql"] == ""
    assert result["intercept_reason"].startswith("no_data: value_not_found:")
    assert all(item.get("stage") != "执行SQL语句" for item in writer.items)


def test_no_data_reason_hard_blocks_execute_even_if_behavior_is_answer():
    for behavior in ("answer", "default", ""):
        writer = _Writer()
        repo = _StubRepository()
        reason = "未在库中找到“小米 14”（商品），暂无法回答。"
        result = asyncio.run(execute_sql(
            {"behavior": behavior, "sql": "SELECT 1", "no_data_reason": reason},
            _Runtime(repo, writer)))
        assert result["behavior"] == "no_data"
        assert result["message"] == reason
        assert result["no_data_reason"] == reason
        assert result["sql"] == ""
        assert result["intercept_reason"] == "no_data_evidence"
        assert repo.calls == []
        assert all(item.get("stage") != "执行SQL语句" for item in writer.items)


def test_no_data_evidence_edges_end_or_reach_blocking_executor():
    evidence = {"no_data_reason": "未在库中找到该取值"}
    assert route_after_behavior({"behavior": "answer", **evidence}) == END
    assert route_after_no_data_check({"behavior": "answer", **evidence}) == END
    assert route_after_value_binding({"behavior": "answer", **evidence}) == END
    # Even validation errors must not let a no_data-evidence state bypass the executor invariant.
    assert route_after_validate({"error": "bad sql", **evidence}) == "execute_sql"


def test_value_binding_no_data_sets_reason():
    writer = _Writer()
    state = {"behavior": "answer", "bound_values": ["华为"],
             "sql": "SELECT SUM(order_amount) FROM fact_order", "table_infos": []}
    with mock.patch.object(guard_module, "repair_value_binding_once",
                           new=mock.AsyncMock(return_value={"accepted": False,
                                                              "repaired_sql": None})):
        result = asyncio.run(sql_value_binding_guard(state, _Runtime(None, writer)))
    assert result["behavior"] == "no_data"
    assert result["no_data_reason"] == result["message"]
