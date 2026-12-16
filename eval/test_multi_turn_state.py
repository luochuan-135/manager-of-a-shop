"""T06: 多轮会话状态、历史裁剪、followup 继承与 API thread_id。"""

from __future__ import annotations

import asyncio
import copy
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent.graph import graph, session_graph  # noqa: E402
from app.agent.history import (  # noqa: E402
    build_turn_input,
    is_followup_carry,
    render_history_block,
    trim_history,
)
from app.agent.nodes.behavior_router import pre_route  # noqa: E402
from app.agent.nodes.merge_retrieved_info import (  # noqa: E402
    _carry_previous_metrics,
    _carry_previous_tables,
)
from app.api.deps import get_chat_service  # noqa: E402
from app.api.routers.chat_router import chat_router  # noqa: E402
from app.core.middleware import RequestIDMiddleware  # noqa: E402
from app.schemas.chat import QuerySchema  # noqa: E402
from app.agent.nodes import value_recall as value_recall_module  # noqa: E402
from app.agent.session_registry import reset as reset_sessions  # noqa: E402
from app.agent.session_registry import stats as session_stats  # noqa: E402
from app.agent.session_registry import touch_session  # noqa: E402
from app.service.chat_service import ChatService  # noqa: E402


def test_compiled_graphs_checkpointer_split():
    assert getattr(graph, "checkpointer", None) is None
    assert getattr(session_graph, "checkpointer", None) is not None


def test_followup_carry_detection():
    assert is_followup_carry("那上个月呢")
    assert is_followup_carry("换成华为再看")
    assert not is_followup_carry("各品类销售额是多少？")
    assert not is_followup_carry("各品类销售额")


def test_pre_route_uses_state_history_flags():
    assert pre_route("那上个月呢", {})["behavior"] == "clarify"
    assert pre_route("那上个月呢", {}, has_prior_turns=True)["behavior"] == "answer"
    assert pre_route("按那个口径列出数据", {})["behavior"] == "clarify"
    assert pre_route("按那个口径列出数据", {}, has_prior_caliber=True)["behavior"] == "answer"


def test_build_turn_input_resets_turn_fields_and_carries_history():
    prev = {
        "query": "2025年1月各品牌销售额",
        "behavior": "answer",
        "sql": "SELECT brand, SUM(order_amount) FROM fact_order",
        "message": None,
        "default_assumption": "销售额=SUM(order_amount)",
        "table_infos": [{
            "name": "fact_order", "role": "fact", "description": "订单",
            "columns": [{"name": "order_amount", "type": "decimal", "role": "measure",
                         "description": "金额", "alias": [], "examples": []}],
        }],
        "metric_infos": [{"name": "销售额", "description": "订单金额合计", "alias": ["销售额"]}],
        "bound_values": ["华为"],
        "turn_count": 1,
        "messages": [],
        "result_row_count": 3,
        "error": "old error",
        "correction_attempts": 2,
        "correction_history": ["old"],
    }
    nxt = build_turn_input("那上个月呢", prev)
    assert nxt["query"] == "那上个月呢"
    assert nxt["followup_carry"] is True
    assert nxt["previous_sql"].startswith("SELECT brand")
    assert nxt["previous_bound_values"] == ["华为"]
    assert nxt["bound_values"] == ["华为"]
    assert nxt["table_infos"] == []
    assert nxt["previous_table_infos"][0]["name"] == "fact_order"
    assert nxt["sql"] == "" and nxt["error"] is None
    assert nxt["correction_attempts"] == 0 and nxt["correction_history"] == []
    assert nxt["turn_count"] == 2
    assert len(nxt["messages"]) == 1 and nxt["messages"][0]["query"] == "2025年1月各品牌销售额"

    fresh = build_turn_input("各品类销售额", prev)
    assert fresh["followup_carry"] is False
    assert fresh["bound_values"] == []
    assert fresh["turn_count"] == 2

    first = build_turn_input("首轮问题")
    assert first["followup_carry"] is False
    assert first["messages"] == [] and first["turn_count"] == 1


def test_trim_history_keeps_recent_turns_and_summary():
    msgs = [{"query": f"q{i}", "behavior": "answer", "sql": "SELECT " + ("x" * 100), "message": ""} for i in range(10)]
    kept, summary = trim_history(msgs, max_turns=3, max_chars=10000)
    assert [m["query"] for m in kept] == ["q7", "q8", "q9"]
    assert "更早 7 轮" in summary
    kept2, summary2 = trim_history(msgs, max_turns=10, max_chars=500)
    assert len(kept2) < 10 and summary2.startswith("更早")
    assert len(kept2) + 0 >= 1


def test_render_history_block_contains_prev_context_and_respects_budget():
    state = {
        "messages": [{"query": "各品牌1月销售额", "behavior": "answer",
                      "sql": "SELECT brand...", "message": "", "result_row_count": 3}],
        "history_summary": "",
        "previous_bound_values": ["华为"],
        "previous_table_infos": [{"name": "fact_order"}],
    }
    text = render_history_block(state)
    assert "各品牌1月销售额" in text and "SELECT brand" in text
    assert "华为" in text and "fact_order" in text
    assert len(render_history_block(state, max_chars=120)) <= 120


def test_carry_previous_tables_and_metrics():
    current_tables = [{"name": "dim_date", "role": "dim", "description": "",
                       "columns": [{"name": "date_id"}]}]
    prev = [
        {"name": "fact_order", "role": "fact", "description": "订单",
         "columns": [{"name": "order_amount"}, {"name": "product_id"}]},
        {"name": "dim_date", "role": "dim", "description": "",
         "columns": [{"name": "date_id"}, {"name": "month"}]},
    ]
    out = _carry_previous_tables(copy.deepcopy(current_tables), prev)
    assert "fact_order" in [t["name"] for t in out]
    date_cols = [c["name"] for t in out if t["name"] == "dim_date" for c in t["columns"]]
    assert "month" in date_cols
    metrics = _carry_previous_metrics([{"name": "销售额"}], [{"name": "销售额"}, {"name": "订单量"}])
    assert [m["name"] for m in metrics] == ["销售额", "订单量"]


class _Snap:
    def __init__(self, values):
        self.values = values


class _FakeGraph:
    checkpointer = object()

    def __init__(self):
        self.store = {}
        self.inputs = []
        self.updates = []

    async def aget_state(self, config):
        tid = config["configurable"]["thread_id"]
        return _Snap(copy.deepcopy(self.store.get(tid, {})))

    async def astream(self, input, context, config, stream_mode="custom"):
        tid = config["configurable"]["thread_id"]
        self.inputs.append((tid, copy.deepcopy(input)))
        state = copy.deepcopy(input)
        state.update({"behavior": "answer", "sql": "SELECT 1", "result_row_count": 1, "message": None})
        self.store[tid] = state
        yield {"stage": "执行SQL语句"}

    async def aupdate_state(self, config, values):
        tid = config["configurable"]["thread_id"]
        self.updates.append((tid, copy.deepcopy(values)))
        state = self.store.get(tid, {})
        state.update(copy.deepcopy(values))
        self.store[tid] = state


def _drain(gen):
    async def _collect():
        return [chunk async for chunk in gen]

    return asyncio.run(_collect())


def test_chat_service_uses_thread_id_and_persists_trimmed_history():
    g = _FakeGraph()
    svc = ChatService(g, None, None, None, None, None, None)
    chunks = _drain(svc.stream_chat("2025年1月各品牌销售额", thread_id="t1"))
    assert chunks == [{"stage": "执行SQL语句"}]
    first_tid, first_input = g.inputs[0]
    assert first_tid == "t1" and first_input["followup_carry"] is False
    assert g.store["t1"]["messages"][0]["query"] == "2025年1月各品牌销售额"

    _drain(svc.stream_chat("那上个月呢", thread_id="t1"))
    second_tid, second_input = g.inputs[1]
    assert second_tid == "t1"
    assert second_input["followup_carry"] is True
    assert second_input["previous_sql"] == "SELECT 1"
    assert second_input["turn_count"] == 2
    assert [m["query"] for m in second_input["messages"]] == ["2025年1月各品牌销售额"]

    _drain(svc.stream_chat("各品类销售额是多少", thread_id="t2"))
    third_tid, third_input = g.inputs[2]
    assert third_tid == "t2" and third_input["turn_count"] == 1 and third_input["previous_sql"] == ""


def test_value_recall_returns_msgpack_serializable_list():
    class _Repo:
        async def query(self, keyword, score_threshold=0.6, limit=5):
            return [{"id": "v1", "value": "华为", "column_id": "c1", "table_id": "dim_product"}]

    class _Runtime:
        context = {"value_es_repository": _Repo()}
        stream_writer = staticmethod(lambda chunk: None)

    result = asyncio.run(value_recall_module.value_recall(
        {"keywords": ["华为"], "query": "华为"}, _Runtime()))
    assert isinstance(result["retrieved_values"], list)


def test_session_registry_lru_evicts_oldest_and_deletes_checkpoint():
    class _Checkpointer:
        def __init__(self):
            self.deleted = []

        def delete_thread(self, thread_id):
            self.deleted.append(thread_id)

    reset_sessions()
    cp = _Checkpointer()
    assert touch_session("s1", cp, max_threads=2) == []
    assert touch_session("s2", cp, max_threads=2) == []
    assert touch_session("s1", cp, max_threads=2) == []  # touch s1 -> s2 is LRU
    assert touch_session("s3", cp, max_threads=2) == ["s2"]
    assert cp.deleted == ["s2"]
    assert session_stats() == {"tracked": 2, "evicted_total": 1}
    reset_sessions()


def test_query_schema_thread_id_validation():
    assert QuerySchema(query="x", thread_id="  abc  ").thread_id == "abc"
    assert QuerySchema(query="x", thread_id="   ").thread_id is None
    assert QuerySchema(query="x").thread_id is None
    with pytest.raises(ValidationError):
        QuerySchema(query="x", thread_id="a" * 129)
    with pytest.raises(ValidationError):
        QuerySchema(query="对话历史：旧问题\n当前问题：销售额是多少")


class _EchoService:
    def __init__(self):
        self.thread_ids = []

    async def stream_chat(self, query, thread_id=None):
        self.thread_ids.append(thread_id)
        yield {"stage": "行为路由"}
        yield {"message": "ok"}


def test_http_query_returns_and_accepts_thread_id():
    app = FastAPI()
    app.include_router(chat_router)
    app.add_middleware(RequestIDMiddleware)
    svc = _EchoService()
    app.dependency_overrides[get_chat_service] = lambda: svc
    client = TestClient(app)
    r1 = client.post("/api/query", json={"query": "hello"})
    assert r1.status_code == 200
    tid = r1.headers["X-Thread-ID"]
    assert tid and svc.thread_ids[0] == tid
    r2 = client.post("/api/query", json={"query": "follow", "thread_id": "t-fixed"})
    assert r2.headers["X-Thread-ID"] == "t-fixed"
    assert svc.thread_ids[1] == "t-fixed"
    r3 = client.post("/api/query", json={"query": "对话历史：旧问题\n当前问题：销售额"})
    assert r3.status_code == 422
    assert len(svc.thread_ids) == 2
