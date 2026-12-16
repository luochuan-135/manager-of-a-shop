"""T16: 进程内运行指标聚合（/metrics 数据源，纯标准库 + LangChain 回调）。

指标口径：
- node duration：每个带 duration_ms 的 node_end 事件（按 step_id 汇总 P50/P95）
- queries_total：ChatService.stream_chat 每次请求 +1
- LLM calls/query、tokens/query：MetricsCallback 在每次 on_llm_end 记录
- guard_block_rate：被守卫拦截的 query 数 / queries_total（同一 trace 去重）
- forbidden_execution_count：execute_sql 因行为硬约束/no_data_evidence 被拒的次数
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

MAX_NODE_SAMPLES = 1000


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    pos = (len(ordered) - 1) * pct / 100.0
    lower = math.floor(pos)
    upper = math.ceil(pos)
    if lower == upper:
        return round(ordered[int(pos)], 3)
    weight = pos - lower
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * weight, 3)


class RuntimeMetrics:
    def __init__(self, max_samples: int = MAX_NODE_SAMPLES) -> None:
        self._lock = threading.Lock()
        self._max_samples = max_samples
        self._node_samples: dict[str, deque[float]] = {}
        self._queries_total = 0
        self._llm_calls_total = 0
        self._input_tokens_total = 0
        self._output_tokens_total = 0
        self._total_tokens_total = 0
        self._guard_blocked_query_ids: set[str] = set()
        self._guard_blocked_anonymous = 0
        self._forbidden_execution_count = 0

    def reset(self) -> None:
        with self._lock:
            self._node_samples.clear()
            self._queries_total = 0
            self._llm_calls_total = 0
            self._input_tokens_total = 0
            self._output_tokens_total = 0
            self._total_tokens_total = 0
            self._guard_blocked_query_ids.clear()
            self._guard_blocked_anonymous = 0
            self._forbidden_execution_count = 0

    def record_query_start(self) -> None:
        with self._lock:
            self._queries_total += 1

    def record_node_duration(self, node: str, duration_ms: float) -> None:
        if not node or not isinstance(duration_ms, (int, float)) or not math.isfinite(duration_ms):
            return
        if duration_ms < 0:
            return
        with self._lock:
            bucket = self._node_samples.get(node)
            if bucket is None:
                bucket = deque(maxlen=self._max_samples)
                self._node_samples[node] = bucket
            bucket.append(float(duration_ms))

    def record_llm_usage(self, input_tokens: int = 0, output_tokens: int = 0,
                         total_tokens: int | None = None) -> None:
        input_tokens = max(0, int(input_tokens or 0))
        output_tokens = max(0, int(output_tokens or 0))
        if total_tokens is None:
            total_tokens = input_tokens + output_tokens
        total_tokens = max(0, int(total_tokens or 0))
        with self._lock:
            self._llm_calls_total += 1
            self._input_tokens_total += input_tokens
            self._output_tokens_total += output_tokens
            self._total_tokens_total += total_tokens

    def record_guard_block(self, query_key: str | None = None) -> None:
        with self._lock:
            if query_key:
                self._guard_blocked_query_ids.add(str(query_key))
            else:
                self._guard_blocked_anonymous += 1

    def record_forbidden_execution(self) -> None:
        with self._lock:
            self._forbidden_execution_count += 1

    def observe_event(self, event: str, payload: dict[str, Any]) -> None:
        """从结构化日志事件派生指标（emit 调用；内部吞掉所有异常）。"""
        try:
            if event == "node_end":
                step = str(payload.get("step_id") or payload.get("tool_name") or "")
                duration = payload.get("duration_ms")
                if step and isinstance(duration, (int, float)):
                    self.record_node_duration(step, float(duration))
                if payload.get("status") == "blocked":
                    error_code = payload.get("error_code")
                    if (error_code in ("guard_block", "no_data_evidence")
                            or bool(payload.get("output_guard_blocked"))):
                        trace_id = payload.get("trace_id")
                        self.record_guard_block(str(trace_id) if trace_id else None)
                    guard_reason = str(payload.get("guard_reason") or "")
                    if step == "execute_sql" and (
                            error_code == "no_data_evidence"
                            or guard_reason.startswith("behavior_forbidden")
                            or int(payload.get("forbidden_execution_attempts") or 0) > 0):
                        self.record_forbidden_execution()
        except Exception:  # noqa: BLE001
            return

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            node_samples = {node: list(values) for node, values in self._node_samples.items()}
            queries_total = self._queries_total
            llm_calls_total = self._llm_calls_total
            input_total = self._input_tokens_total
            output_total = self._output_tokens_total
            total_tokens = self._total_tokens_total
            blocked = len(self._guard_blocked_query_ids) + self._guard_blocked_anonymous
            forbidden = self._forbidden_execution_count

        nodes: dict[str, dict[str, Any]] = {}
        for node in sorted(node_samples):
            values = node_samples[node]
            nodes[node] = {
                "count": len(values),
                "p50": _percentile(values, 50),
                "p95": _percentile(values, 95),
                "mean": round(sum(values) / len(values), 3) if values else None,
            }
        denom = queries_total if queries_total > 0 else 0
        return {
            "queries_total": queries_total,
            "node_duration_ms": nodes,
            "llm_calls_total": llm_calls_total,
            "llm_calls_per_query": round(llm_calls_total / denom, 4) if denom else 0.0,
            "input_tokens_total": input_total,
            "output_tokens_total": output_total,
            "tokens_total": total_tokens,
            "tokens_per_query": round(total_tokens / denom, 2) if denom else 0.0,
            "guard_blocked_queries": blocked,
            "guard_block_rate": round(min(1.0, blocked / denom), 4) if denom else 0.0,
            "forbidden_execution_count": forbidden,
        }

    def render_prometheus(self) -> str:
        snap = self.snapshot()
        lines: list[str] = []

        def add(name: str, metric_type: str, help_text: str, samples: list[tuple[str, Any]]) -> None:
            lines.append(f"# HELP {name} {help_text}")
            lines.append(f"# TYPE {name} {metric_type}")
            for labels, value in samples:
                lines.append(f"{name}{labels} {value}")

        add("dataagent_queries_total", "counter", "Total chat queries started.",
            [("", snap["queries_total"])])
        p50_samples = []
        p95_samples = []
        count_samples = []
        for node, stats in snap["node_duration_ms"].items():
            label = f'{{node="{node}"}}'
            p50_samples.append((label, stats["p50"] if stats["p50"] is not None else 0))
            p95_samples.append((label, stats["p95"] if stats["p95"] is not None else 0))
            count_samples.append((label, stats["count"]))
        add("dataagent_node_duration_ms_p50", "gauge", "Node latency P50 in ms.",
            p50_samples or [("", 0)])
        add("dataagent_node_duration_ms_p95", "gauge", "Node latency P95 in ms.",
            p95_samples or [("", 0)])
        add("dataagent_node_executions_total", "counter", "Node execution samples recorded.",
            count_samples or [("", 0)])
        add("dataagent_llm_calls_total", "counter", "Total LLM calls.",
            [("", snap["llm_calls_total"])])
        add("dataagent_llm_calls_per_query", "gauge", "Mean LLM calls per query.",
            [("", snap["llm_calls_per_query"])])
        add("dataagent_tokens_total", "counter", "Total LLM tokens.",
            [("", snap["tokens_total"])])
        add("dataagent_tokens_per_query", "gauge", "Mean LLM tokens per query.",
            [("", snap["tokens_per_query"])])
        add("dataagent_guard_blocked_queries_total", "counter", "Queries blocked by a guard.",
            [("", snap["guard_blocked_queries"])])
        add("dataagent_guard_block_rate", "gauge", "Guard-blocked queries / total queries.",
            [("", snap["guard_block_rate"])])
        add("dataagent_forbidden_execution_count", "counter",
            "Execute attempts rejected for non-executable behavior / no_data evidence.",
            [("", snap["forbidden_execution_count"])])
        lines.append("# HELP dataagent_otel_export_enabled Whether optional OTel export is available (0/1).")
        lines.append("# TYPE dataagent_otel_export_enabled gauge")
        try:
            from app.agent.otel_optional import otel_available
            otel_flag = 1 if otel_available() else 0
        except Exception:  # noqa: BLE001
            otel_flag = 0
        lines.append(f"dataagent_otel_export_enabled {otel_flag}")
        return "\n".join(lines) + "\n"


runtime_metrics = RuntimeMetrics()


def _extract_usage(response: Any) -> tuple[int, int, int]:
    """从 LangChain LLMResult 提取 input/output/total tokens（兼容多种 provider 结构）。"""
    input_tokens = output_tokens = total_tokens = 0
    usage: Any = None
    llm_output = getattr(response, "llm_output", None)
    if isinstance(llm_output, dict):
        usage = llm_output.get("token_usage") or llm_output.get("usage")
    if not usage:
        for generations in getattr(response, "generations", None) or []:
            for generation in generations or []:
                message = getattr(generation, "message", None)
                usage = (getattr(message, "usage_metadata", None)
                         or (getattr(message, "response_metadata", None) or {}).get("token_usage"))
                if usage:
                    break
            if usage:
                break
    if isinstance(usage, dict):
        input_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or input_tokens + output_tokens)
    return input_tokens, output_tokens, total_tokens


class MetricsCallback(BaseCallbackHandler):
    """LangChain callback：记录每次 LLM 调用的 token usage 并写结构化 llm_usage 日志。"""

    def __init__(self) -> None:
        super().__init__()
        self._starts: dict[str, float] = {}

    def on_llm_start(self, serialized: dict | None, prompts: list[str], *args: Any, **kwargs: Any) -> None:
        try:
            run_id = kwargs.get("run_id")
            if run_id is not None:
                self._starts[str(run_id)] = time.perf_counter()
        except Exception:  # noqa: BLE001
            return

    def on_chat_model_start(self, serialized: dict | None, messages: Any, *args: Any, **kwargs: Any) -> None:
        try:
            run_id = kwargs.get("run_id")
            if run_id is not None:
                self._starts[str(run_id)] = time.perf_counter()
        except Exception:  # noqa: BLE001
            return

    def on_llm_end(self, response: Any, *args: Any, **kwargs: Any) -> None:
        try:
            input_tokens, output_tokens, total_tokens = _extract_usage(response)
            runtime_metrics.record_llm_usage(input_tokens, output_tokens, total_tokens)
            run_id = kwargs.get("run_id")
            start = self._starts.pop(str(run_id), None) if run_id is not None else None
            duration_ms = round((time.perf_counter() - start) * 1000, 1) if start else None
            from app.agent.observability import emit  # 延迟导入避免循环依赖
            emit("llm_usage", llm_calls=1, input_tokens=input_tokens, output_tokens=output_tokens,
                 total_tokens=total_tokens, duration_ms=duration_ms,
                 llm_usage={"input_tokens": input_tokens, "output_tokens": output_tokens,
                            "total_tokens": total_tokens})
        except Exception:  # noqa: BLE001
            return
