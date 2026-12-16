"""T11 指标语义层离线测试：seed 完整性、迁移列、Qdrant payload 与 prompt 注入。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent.nodes import generate_sql as generate_sql_module  # noqa: E402
from app.config.meta_config import meta_config  # noqa: E402
from app.models.mysql.metric_info_mysql import MetricInfoMySQL  # noqa: E402
from app.prompt.prompt_loader import load_prompt  # noqa: E402
from app.repositories.mysql.meta_mysql_repository import METRIC_SEMANTIC_COLUMNS  # noqa: E402
from app.service.meta_knowledge_service import MetaKnowledgeService  # noqa: E402

SEMANTIC_FIELDS = ("definition", "aggregation", "default_time_range",
                   "dimension_constraints", "synonyms", "owner")


def test_metric_seed_has_at_least_10_complete_metrics_and_keeps_legacy():
    metrics = meta_config.metrics
    assert len(metrics) >= 10
    names = [m.name for m in metrics]
    assert len(names) == len(set(names))
    assert "GMV" in names and "AOV" in names  # 旧指标保留
    all_columns = {
        f"{table.name}.{column.name}"
        for table in meta_config.tables
        for column in table.columns
    }
    for metric in metrics:
        for field in SEMANTIC_FIELDS:
            value = getattr(metric, field)
            assert value not in (None, "", []), f"{metric.name} 缺少 {field}"
        assert metric.description.strip()
        assert metric.alias and metric.relevant_columns
        for column_id in metric.relevant_columns:
            assert column_id in all_columns, f"{metric.name} relevant_columns 不存在: {column_id}"


def test_meta_sql_and_migration_define_all_semantic_columns():
    meta_sql = (ROOT / "infra" / "docker" / "mysql" / "meta.sql").read_text(encoding="utf-8")
    required = [name for name, _ddl in METRIC_SEMANTIC_COLUMNS]
    assert required == ["definition", "aggregation", "default_time_range",
                        "dimension_constraints", "synonyms", "owner",
                        "external_evidence_status"]
    for name in required:
        assert name in meta_sql, f"meta.sql 缺少 {name}"


def test_external_evidence_status_governance_ledger_matches_l16():
    import json

    evidence = json.loads((ROOT / "eval" / "crawlers" / "evidence" / "external_metric_evidence"
                           / "external_metric_evidence.json").read_text(encoding="utf-8"))
    expected = {m["metric_name"]: m["alignment_status"] for m in evidence["metrics"]}
    configured = {m.name: m.external_evidence_status for m in meta_config.metrics}
    assert configured == expected
    assert sum(1 for v in configured.values() if v == "aligned") == 5
    assert sum(1 for v in configured.values() if v == "conflict") == 1
    assert sum(1 for v in configured.values() if v == "blocked") == 6
    assert all(v in {"aligned", "conflict", "blocked", "pending_review"} for v in configured.values())


def test_metric_qdrant_payload_and_generate_sql_prompt_receive_semantic_fields():
    metric = MetricInfoMySQL(
        id="销售额",
        name="销售额",
        description="统计周期内订单成交金额合计",
        relevant_columns=["fact_order.order_amount"],
        alias=["销售金额"],
        definition="销售额 = SUM(fact_order.order_amount)",
        aggregation="SUM(fact_order.order_amount)",
        default_time_range="2025-01-01~2025-03-31",
        dimension_constraints=["可按品类/品牌/大区拆分"],
        synonyms=["销售总额", "销售收入"],
        owner="数据产品组",
    )
    payload = MetaKnowledgeService._convert_metric_info_from_mysql_to_qdrant(None, metric)
    assert payload["definition"] == metric.definition
    assert payload["aggregation"] == metric.aggregation
    assert payload["default_time_range"] == metric.default_time_range
    assert payload["dimension_constraints"] == metric.dimension_constraints
    assert payload["synonyms"] == metric.synonyms
    assert payload["owner"] == metric.owner

    class _FakeChain:
        last_payload = None

        def __or__(self, _other):
            return self

        async def ainvoke(self, payload):
            type(self).last_payload = payload
            return "SELECT SUM(order_amount) FROM fact_order"

    class _FakePrompt:
        def __init__(self, *args, **kwargs):
            pass

        def __or__(self, _other):
            return _FakeChain()

    state = {
        "query": "二月销售额是多少",
        "table_infos": [],
        "metric_infos": [payload],
        "date_info": {},
        "db_info": {},
    }
    runtime = SimpleNamespace(stream_writer=lambda chunk: None)
    _FakeChain.last_payload = None
    with (mock.patch.object(generate_sql_module, "PromptTemplate", new=_FakePrompt),
          mock.patch.object(generate_sql_module, "check_sql", return_value=[])):
        result = asyncio.run(generate_sql_module.generate_sql(state, runtime))
    assert result["sql"].startswith("SELECT")
    captured = _FakeChain.last_payload
    assert captured is not None
    assert captured["metric_infos"][0]["definition"] == metric.definition
    assert captured["metric_infos"][0]["synonyms"] == metric.synonyms

    rendered = load_prompt("generate_sql").format(
        table_infos=captured["table_infos"],
        metric_infos=captured["metric_infos"],
        date_info=captured["date_info"],
        db_info=captured["db_info"],
        query=captured["query"],
    )
    for expected in (metric.name, metric.definition, metric.aggregation,
                     metric.default_time_range, metric.synonyms[0], metric.owner):
        assert expected in rendered
