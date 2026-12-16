"""可选 OpenTelemetry 导出钩子。

约束：不把 opentelemetry 作为硬依赖；依赖缺失时静默 no-op，仅在已安装时导出 span 属性。
"""

from __future__ import annotations

import importlib.util
from typing import Any


def otel_available() -> bool:
    return importlib.util.find_spec("opentelemetry") is not None


def maybe_export_span(payload: dict[str, Any]) -> bool:
    """若环境安装了 opentelemetry 则导出一条 span；否则直接返回 False（不抛异常）。"""
    if not otel_available():
        return False
    try:
        from opentelemetry import trace

        tracer = trace.get_tracer("data-agent")
        span_name = str(payload.get("step_id") or payload.get("event") or "event")
        with tracer.start_as_current_span(span_name) as span:
            for key in ("event", "trace_id", "span_id", "parent_span_id", "step_id",
                        "tool_name", "status", "duration_ms", "error_code", "behavior"):
                value = payload.get(key)
                if value is not None:
                    span.set_attribute(f"dataagent.{key}", value)
            usage = payload.get("total_tokens")
            if usage is not None:
                span.set_attribute("dataagent.total_tokens", int(usage))
        return True
    except Exception:  # noqa: BLE001
        return False
