"""T12: 默认语义指标上下文注入与 ablation 关闭测试（离线）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent.nodes.semantic_metric_context import (  # noqa: E402
    metric_row_to_state,
    select_semantic_metrics,
    semantic_metric_context,
)
from app.config.app_config import app_config  # noqa: E402


def _row(name: str = "销售额"):
    return SimpleNamespace(
        id=name,
        name=name,
        description="统计周期内订单成交金额合计",
        alias=["销售金额", "销售收入"],
        definition="销售额 = SUM(fact_order.order_amount)",
        aggregation="SUM(fact_order.order_amount)",
        default_time_range="2025-01-01~2025-03-31",
        dimension_constraints=["可按品类/品牌/大区拆分"],
        synonyms=["销售总额", "订单金额"],
        owner="数据产品组",
    )


class _Repo:
    def __init__(self, rows):
        self.rows = rows
        self.calls = 0

    async def get_metric_infos(self):
        self.calls += 1
        return self.rows


class _Runtime:
    def __init__(self, rows):
        self.context = {"meta_mysql_repository": _Repo(rows)}
        self.stream_writer = lambda chunk: None


def test_select_semantic_metrics_by_name_synonym_alias():
    row = _row()
    assert [m["name"] for m in select_semantic_metrics("2025年1月各品牌销售额是多少？", [row])] == ["销售额"]
    assert [m["name"] for m in select_semantic_metrics("看下销售总额", [row])] == ["销售额"]
    assert select_semantic_metrics("随便聊聊今天天气", [row]) == []
    state_dict = metric_row_to_state(row)
    for field in ("definition", "aggregation", "default_time_range",
                  "dimension_constraints", "synonyms", "owner"):
        assert state_dict[field]


def test_semantic_metric_context_injects_full_semantic_fields_by_default():
    assert app_config.ablation.skip_semantic_metric_context is False
    runtime = _Runtime([_row()])
    state = {"query": "2025 年 1 月销售额是多少？", "behavior": "answer", "metric_infos": []}
    result = asyncio.run(semantic_metric_context(state, runtime))
    metrics = result["metric_infos"]
    assert len(metrics) == 1
    metric = metrics[0]
    assert metric["name"] == "销售额"
    assert metric["definition"].startswith("销售额 = SUM")
    assert metric["aggregation"] == "SUM(fact_order.order_amount)"
    assert metric["default_time_range"]
    assert metric["dimension_constraints"] and metric["synonyms"] and metric["owner"]
    assert runtime.context["meta_mysql_repository"].calls == 1


def test_semantic_metric_context_enriches_existing_and_unmatched_unchanged():
    runtime = _Runtime([_row()])
    state = {
        "query": "销售额是多少",
        "behavior": "answer",
        "metric_infos": [{"name": "销售额", "description": "旧描述", "alias": ["销售额"]},
                         {"name": "其他指标", "description": "keep", "alias": []}],
    }
    result = asyncio.run(semantic_metric_context(state, runtime))
    by_name = {m["name"]: m for m in result["metric_infos"]}
    assert len(by_name) == 2  # 不重复注入
    assert by_name["销售额"]["definition"].startswith("销售额 = SUM")
    assert by_name["销售额"]["description"] == "旧描述"  # 保留已有字段
    assert by_name["其他指标"]["description"] == "keep"

    unmatched = asyncio.run(semantic_metric_context(
        {"query": "随便聊聊", "behavior": "answer", "metric_infos": []}, runtime))
    assert unmatched["metric_infos"] == []


def test_semantic_metric_context_ablation_off_skips_injection():
    original = app_config.ablation.skip_semantic_metric_context
    app_config.ablation.skip_semantic_metric_context = True
    try:
        runtime = _Runtime([_row()])
        state = {"query": "销售额是多少", "behavior": "answer", "metric_infos": []}
        result = asyncio.run(semantic_metric_context(state, runtime))
        assert result["metric_infos"] == []
        assert runtime.context["meta_mysql_repository"].calls == 0
    finally:
        app_config.ablation.skip_semantic_metric_context = original
