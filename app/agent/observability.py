"""D2-2 可观测性三层：结构化单行 JSON 日志埋点（纯辅助模块，无副作用）。

设计边界（写死）：
- **只写日志，不改状态**：本模块不读写 ``DataAgentState``，不调 repository，不改变任何返回值；
- **埋点异常绝不影响主流程**：``emit`` / ``elapsed_ms`` / ``classify_error`` 全部内部 try/except；
- **固定字段**：``ts`` / ``trace_id`` / ``step_id`` / ``tool_name`` / ``error_code`` /
  ``behavior`` / ``output_guard_blocked``（缺失时写 ``None``，字段始终存在）；
- **trace_id 复用** ``app.core.context.request_id_ctx_var``（不改变其语义）；
- **脱敏**：SQL / 问题文本只输出 ``*_len``、``*_head``（前 80 字符，中文替换为 ``*``）与
  ``*_sha256_12``；不输出数据库连接串、密钥、完整结果行（只输出行数）。

日志形态：``logger.info(json.dumps(payload, ensure_ascii=False))``，JSON 本身为单行
（换行/控制字符被 json 转义），可被 ``jq`` / ``Select-String`` 按行解析。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Iterator

from app.agent.metrics_registry import runtime_metrics
from app.agent.otel_optional import maybe_export_span
from app.core.context import request_id_ctx_var
from app.core.logging import logger

FIXED_FIELDS = (
    "ts",
    "trace_id",
    "step_id",
    "tool_name",
    "error_code",
    "behavior",
    "output_guard_blocked",
    "span_id",
    "parent_span_id",
    "duration_ms",
)

_span_ctx_var: ContextVar[dict[str, Any] | None] = ContextVar("obs_span_ctx", default=None)


@contextmanager
def span_scope(step_id: str, tool_name: str | None = None) -> Iterator[dict[str, Any]]:
    """为节点/查询建立 span 上下文；嵌套时自动记录 parent_span_id。"""
    parent = _span_ctx_var.get()
    span = {
        "span_id": uuid.uuid4().hex[:16],
        "parent_span_id": parent.get("span_id") if parent else None,
        "step_id": str(step_id or ""),
        "tool_name": str(tool_name or step_id or ""),
    }
    token = _span_ctx_var.set(span)
    try:
        yield span
    finally:
        _span_ctx_var.reset(token)


def current_span() -> dict[str, Any] | None:
    return _span_ctx_var.get()

TEXT_HEAD_LIMIT = 80

# 中日韩字符 + CJK 标点 + 全角字符
_CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")
# 连接串 / 密钥形态：命中即整体替换为 ***
_CONN_RE = re.compile(r"(?i)\b(?:mysql|postgres(?:ql)?|redis|mongodb|amqp|kafka)://[^\s'\"，。]+")
_SECRET_RE = re.compile(
    r"(?i)\b(?:api[_-]?key|access[_-]?key|secret|password|passwd|token|authorization|bearer)"
    r"\s*[=:]\s*[^\s,;]+")
# 错误分类：顺序敏感（先结构/语法，再 schema，再限流/5xx，再 provider，最后连接）
_ERROR_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"guard[_ ]?block|blocked_by_guard|output_guard|intercepted", re.I), "guard_block"),
    (re.compile(r"\b1064\b|syntax error|语法错误|syntax", re.I), "db_syntax_error"),
    (re.compile(r"unknown column|unknown table|doesn't exist|does not exist|no such column|"
                r"no such table|字段不存在|列不存在|表不存在|1054|1146", re.I), "db_schema_error"),
    (re.compile(r"\b429\b|rate limit|too many requests", re.I), "llm_rate_limit"),
    (re.compile(r"\b5\d\d\b|server error|service unavailable|bad gateway", re.I), "llm_server_error"),
    (re.compile(r"openai|langchain|deepseek|anthropic|dashscope|llm|chat model", re.I), "llm_error"),
    (re.compile(r"connect|connection|operationalerror|timeout|timed out|接口|服务", re.I),
     "db_connection_error"),
    (re.compile(r"graph|langgraph|recursion|node", re.I), "graph_error"),
)


def _now_ts() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _trace_id() -> str | None:
    """复用请求上下文里的 request_id；无上下文时返回 None（不生成新 id，避免假关联）。"""
    try:
        value = request_id_ctx_var.get()
    except Exception:  # noqa: BLE001
        return None
    return None if value is None else str(value)


def _scrub(value: str) -> str:
    """去掉连接串/密钥形态文本（额外保险，调用方仍应只传脱敏字段）。"""
    try:
        value = _CONN_RE.sub("***", value)
        value = _SECRET_RE.sub("***", value)
        return value
    except Exception:  # noqa: BLE001
        return "***"


def redact_text(text: Any, limit: int = TEXT_HEAD_LIMIT) -> dict[str, Any]:
    """文本脱敏：只保留长度、截断前 ``limit`` 字符（中文→``*``）与短 hash。"""
    try:
        raw = "" if text is None else str(text)
        head = _CJK_RE.sub("*", raw[:limit])
        return {
            "len": len(raw),
            "head": head,
            "sha256_12": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12],
        }
    except Exception:  # noqa: BLE001
        return {"len": None, "head": None, "sha256_12": None}


def elapsed_ms(start: float | None) -> float | None:
    """从 ``time.perf_counter()`` 起点计算毫秒；异常返回 None。"""
    try:
        if start is None:
            return None
        return round((time.perf_counter() - start) * 1000, 1)
    except Exception:  # noqa: BLE001
        return None


def classify_error(exc: BaseException | str | None) -> str:
    """把异常/错误文本收敛为稳定错误码；无法分类时返回 ``unclassified_error``。"""
    try:
        if exc is None:
            return "none"
        text = exc if isinstance(exc, str) else f"{type(exc).__name__}: {exc}"
        for pattern, code in _ERROR_RULES:
            if pattern.search(text):
                return code
        return "unclassified_error"
    except Exception:  # noqa: BLE001
        return "unclassified_error"


def emit(event: str, **fields: Any) -> None:
    """输出一条结构化 JSON 日志；任何异常都被吞掉，绝不冒泡到主流程。"""
    try:
        span = _span_ctx_var.get()
        payload: dict[str, Any] = {
            "ts": _now_ts(),
            "event": str(event),
            "trace_id": _trace_id(),
            "step_id": span.get("step_id") if span else None,
            "tool_name": span.get("tool_name") if span else None,
            "error_code": None,
            "behavior": None,
            "output_guard_blocked": None,
            "span_id": span.get("span_id") if span else None,
            "parent_span_id": span.get("parent_span_id") if span else None,
            "duration_ms": None,
        }
        for key, value in fields.items():
            if isinstance(value, str):
                payload[key] = _scrub(value)
            else:
                payload[key] = value
        logger.info(json.dumps(payload, ensure_ascii=False, default=str))
        runtime_metrics.observe_event(str(event), payload)
        maybe_export_span(payload)
    except Exception:  # noqa: BLE001
        return


def traced_node(name: str, fn, *, emits_own: bool = True):
    """包装 LangGraph 节点：建立 span/parent 上下文；对未自带埋点的节点补 node_start/node_end。"""
    async def wrapped(state, runtime):
        start = time.perf_counter()
        with span_scope(name, name):
            if not emits_own:
                behavior = state.get("behavior") if hasattr(state, "get") else None
                blocked = state.get("output_guard_blocked") if hasattr(state, "get") else None
                emit("node_start", step_id=name, tool_name=name,
                     behavior=behavior, output_guard_blocked=blocked)
            try:
                result = await fn(state, runtime)
            except Exception as exc:  # noqa: BLE001
                if not emits_own:
                    emit("node_end", step_id=name, tool_name=name,
                         duration_ms=elapsed_ms(start), status="error",
                         error_code=classify_error(exc))
                raise
            if not emits_own:
                emit("node_end", step_id=name, tool_name=name,
                     duration_ms=elapsed_ms(start), status="ok")
            return result

    wrapped.__name__ = getattr(fn, "__name__", name)
    wrapped.__doc__ = getattr(fn, "__doc__", None)
    return wrapped
