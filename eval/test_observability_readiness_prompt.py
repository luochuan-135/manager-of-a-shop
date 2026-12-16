"""T16/T17/T18 离线测试：/metrics 指标聚合、span/parent 结构化日志、/readyz 实时探测、Prompt 示例组件。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent import observability  # noqa: E402
from app.agent.metrics_registry import MetricsCallback, runtime_metrics  # noqa: E402
from app.agent.nodes import generate_sql as generate_sql_module  # noqa: E402
from app.core import readiness  # noqa: E402
from app.prompt.prompt_loader import load_prompt  # noqa: E402
from app.config.app_config import app_config  # noqa: E402


def _reset_metrics() -> None:
    runtime_metrics.reset()


def test_metrics_registry_snapshot_and_prometheus_render():
    _reset_metrics()
    runtime_metrics.record_query_start()
    runtime_metrics.record_query_start()
    runtime_metrics.record_node_duration("generate_sql", 100.0)
    runtime_metrics.record_node_duration("generate_sql", 300.0)
    runtime_metrics.record_llm_usage(100, 50, 150)
    runtime_metrics.record_llm_usage(200, 100, 300)
    runtime_metrics.record_guard_block("trace-1")
    runtime_metrics.record_forbidden_execution()

    snap = runtime_metrics.snapshot()
    assert snap["queries_total"] == 2
    assert snap["node_duration_ms"]["generate_sql"] == {
        "count": 2, "p50": 200.0, "p95": 290.0, "mean": 200.0,
    }
    assert snap["llm_calls_total"] == 2
    assert snap["llm_calls_per_query"] == 1.0
    assert snap["tokens_total"] == 450
    assert snap["tokens_per_query"] == 225.0
    assert snap["guard_block_rate"] == 0.5
    assert snap["forbidden_execution_count"] == 1

    text = runtime_metrics.render_prometheus()
    for expected in (
        "dataagent_queries_total 2",
        'dataagent_node_duration_ms_p50{node="generate_sql"} 200.0',
        'dataagent_node_duration_ms_p95{node="generate_sql"} 290.0',
        "dataagent_llm_calls_per_query 1.0",
        "dataagent_tokens_per_query 225.0",
        "dataagent_guard_block_rate 0.5",
        "dataagent_forbidden_execution_count 1",
    ):
        assert expected in text
    _reset_metrics()


def test_emit_adds_span_parent_and_records_events(monkeypatch):
    _reset_metrics()
    captured: list[str] = []
    monkeypatch.setattr(observability.logger, "info", lambda message, *a, **k: captured.append(str(message)))
    from app.core.context import request_id_ctx_var

    token = request_id_ctx_var.set("trace-abc")
    try:
        with observability.span_scope("query", "chat_service.stream_chat") as outer:
            with observability.span_scope("generate_sql", "generate_sql") as inner:
                observability.emit("node_end", step_id="generate_sql",
                                   tool_name="generate_sql", duration_ms=12.5, status="ok")
                observability.emit("llm_usage", llm_calls=1, input_tokens=10,
                                   output_tokens=5, total_tokens=15, duration_ms=3.0,
                                   llm_usage={"input_tokens": 10, "output_tokens": 5,
                                              "total_tokens": 15})
        assert inner["parent_span_id"] == outer["span_id"]
    finally:
        request_id_ctx_var.reset(token)

    payloads = [json.loads(item) for item in captured]
    node_end = payloads[0]
    assert node_end["event"] == "node_end"
    assert node_end["trace_id"] == "trace-abc"
    assert node_end["step_id"] == "generate_sql"
    assert node_end["span_id"] == inner["span_id"]
    assert node_end["parent_span_id"] == outer["span_id"]
    assert node_end["duration_ms"] == 12.5
    llm_usage = payloads[1]
    assert llm_usage["event"] == "llm_usage"
    assert llm_usage["span_id"] == inner["span_id"]
    assert llm_usage["llm_usage"]["total_tokens"] == 15
    assert runtime_metrics.snapshot()["node_duration_ms"]["generate_sql"]["p50"] == 12.5

    runtime_metrics.record_query_start()
    observability.emit("node_end", step_id="sql_guard", tool_name="sql_output_guard",
                       status="blocked", error_code="guard_block", output_guard_blocked=True,
                       duration_ms=2.0)
    observability.emit("node_end", step_id="execute_sql", tool_name="execute_sql",
                       status="blocked", error_code="guard_block", executed=False,
                       guard_reason="behavior_forbidden:clarify",
                       forbidden_execution_attempts=1, duration_ms=1.0)
    snap = runtime_metrics.snapshot()
    assert snap["guard_block_rate"] == 1.0
    assert snap["forbidden_execution_count"] == 1
    _reset_metrics()


def test_metrics_callback_extracts_token_usage_and_logs(monkeypatch):
    _reset_metrics()
    captured: list[str] = []
    monkeypatch.setattr(observability.logger, "info", lambda message, *a, **k: captured.append(str(message)))
    callback = MetricsCallback()
    message = SimpleNamespace(usage_metadata={
        "input_tokens": 120, "output_tokens": 30, "total_tokens": 150,
    })
    response = SimpleNamespace(
        llm_output={},
        generations=[[SimpleNamespace(message=message, response_metadata={})]],
    )
    callback.on_llm_start({}, ["prompt"], run_id="run-1")
    with observability.span_scope("generate_sql", "generate_sql"):
        callback.on_llm_end(response, run_id="run-1")
    snap = runtime_metrics.snapshot()
    assert snap["llm_calls_total"] == 1
    assert snap["tokens_total"] == 150
    payload = json.loads(captured[-1])
    assert payload["event"] == "llm_usage"
    assert payload["span_id"] is not None
    assert payload["input_tokens"] == 120 and payload["output_tokens"] == 30
    assert payload["llm_usage"] == {"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}
    _reset_metrics()


def test_readyz_probe_failure_recovery_cache_and_timeout():
    async def run() -> None:
        state = SimpleNamespace()
        calls = {"fail": 0, "ok": 0}

        async def fail_probe(_timeout):
            calls["fail"] += 1
            return {"mysql_dw": "failed", "mysql_meta": "ok"}

        async def ok_probe(_timeout):
            calls["ok"] += 1
            return {"mysql_dw": "ok", "mysql_meta": "ok"}

        code, payload = await readiness.check_readiness(
            state, probe=fail_probe, cache_ttl=10, now=100)
        assert code == 503 and payload["status"] == "unavailable"
        assert payload["failed"] == ["mysql_dw"] and payload["cached"] is False

        # 缓存期内即使后端恢复，仍返回上次失败结果（不重复探测）
        code, payload = await readiness.check_readiness(
            state, probe=ok_probe, cache_ttl=10, now=105)
        assert code == 503 and payload["cached"] is True
        assert calls["ok"] == 0

        # 缓存过期后恢复
        code, payload = await readiness.check_readiness(
            state, probe=ok_probe, cache_ttl=10, now=111)
        assert code == 200 and payload["status"] == "ok" and payload["cached"] is False
        assert calls["ok"] == 1

        # 再次故障
        code, payload = await readiness.check_readiness(
            state, probe=fail_probe, cache_ttl=10, now=122)
        assert code == 503 and payload["cached"] is False

        async def boom_probe(_timeout):
            raise RuntimeError("boom")

        code, payload = await readiness.check_readiness(
            state, probe=boom_probe, cache_ttl=0, now=130)
        assert code == 503 and payload["failed"] == ["probe_error"]

        async def slow_probe():
            await asyncio.sleep(0.2)

        async def fast_probe():
            return None

        result = await readiness.probe_dependencies(
            timeout=0.01, probes={"slow": slow_probe, "fast": fast_probe})
        assert result == {"slow": "failed", "fast": "ok"}

    asyncio.run(run())


def test_readyz_endpoint_returns_503_and_200():
    app = FastAPI()
    app.state.probe_mode = "fail"

    async def dynamic_probe(_timeout):
        return {"mysql_dw": "ok" if app.state.probe_mode == "ok" else "failed"}

    @app.get("/readyz")
    async def readyz():
        code, payload = await readiness.check_readiness(
            app.state, probe=dynamic_probe, cache_ttl=0)
        return JSONResponse(status_code=code, content=payload)

    client = TestClient(app)
    resp = client.get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["status"] == "unavailable"
    app.state.probe_mode = "ok"
    resp = client.get("/readyz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_generate_sql_prompt_examples_component_strip_and_toggle():
    template = load_prompt("generate_sql")
    assert "【示例】" in template
    assert template.count("示例 ") >= 3
    stripped = generate_sql_module.strip_prompt_examples(template)
    assert "【示例】" not in stripped
    assert "【任务要求】" in stripped and "用户查询如下：" in stripped
    assert stripped == generate_sql_module.strip_prompt_examples(stripped)

    captured_templates: list[str] = []

    class _FakeChain:
        def __or__(self, _other):
            return self

        async def ainvoke(self, _payload):
            return "SELECT 1"

    class _FakePrompt:
        def __init__(self, *args, **kwargs):
            captured_templates.append(kwargs.get("template", args[0] if args else ""))

        def __or__(self, _other):
            return _FakeChain()

    state = {"query": "2025 年 1 月销售额", "table_infos": [], "metric_infos": [],
             "date_info": {}, "db_info": {}}
    runtime = SimpleNamespace(stream_writer=lambda chunk: None)
    original = app_config.ablation.skip_prompt_examples
    try:
        with (mock.patch.object(generate_sql_module, "PromptTemplate", new=_FakePrompt),
              mock.patch.object(generate_sql_module, "check_sql", return_value=[])):
            app_config.ablation.skip_prompt_examples = True
            asyncio.run(generate_sql_module.generate_sql(state, runtime))
            app_config.ablation.skip_prompt_examples = False
            asyncio.run(generate_sql_module.generate_sql(state, runtime))
    finally:
        app_config.ablation.skip_prompt_examples = original
    assert len(captured_templates) == 2
    assert "【示例】" not in captured_templates[0]
    assert "【示例】" in captured_templates[1]


def test_prompt_examples_are_synthetic_and_not_from_eval_datasets():
    template = load_prompt("generate_sql")
    example_questions = [
        line.split("问题：", 1)[1].strip()
        for line in template.splitlines() if line.startswith("问题：")
    ]
    assert len(example_questions) == 3
    eval_questions: set[str] = set()
    for rel in ("eval/dataset/nl2sql_C5.jsonl", "eval/dataset/nl2sql_mt_dev.jsonl",
                "eval/dataset/nl2sql_C5v2.jsonl"):
        path = ROOT / rel
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("question"):
                eval_questions.add(record["question"])
            for turn in record.get("turns") or []:
                if turn.get("user"):
                    eval_questions.add(turn["user"])
    assert all(q not in eval_questions for q in example_questions)
    assert all("2024 年" in q for q in example_questions)
