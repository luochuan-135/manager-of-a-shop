"""进程内会话 thread_id 注册表（LRU 上限，防止 InMemorySaver 无限增长）。

说明：InMemorySaver 本身不带淘汰策略；这里仅追踪最近使用的 thread_id，
超过 `SESSION_MAX_THREADS`（默认 512）时淘汰最久未使用会话并调用 checkpointer.delete_thread。
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from typing import Any

DEFAULT_MAX_SESSIONS = 512

_lock = threading.Lock()
_threads: OrderedDict[str, None] = OrderedDict()
_evicted_total = 0


def max_sessions() -> int:
    try:
        value = int(os.getenv("SESSION_MAX_THREADS", str(DEFAULT_MAX_SESSIONS)))
    except (TypeError, ValueError):
        value = DEFAULT_MAX_SESSIONS
    return max(1, value)


def touch_session(thread_id: str, checkpointer: Any | None = None, *,
                  max_threads: int | None = None) -> list[str]:
    """登记/更新 thread_id 最近使用；超限时 LRU 淘汰并删除旧 checkpoint。返回被淘汰的 thread_id。"""
    global _evicted_total
    limit = max(1, int(max_threads)) if max_threads is not None else max_sessions()
    evicted: list[str] = []
    with _lock:
        if thread_id in _threads:
            _threads.move_to_end(thread_id)
            return evicted
        _threads[thread_id] = None
        while len(_threads) > limit:
            old_id, _ = _threads.popitem(last=False)
            evicted.append(old_id)
            _evicted_total += 1
    if checkpointer is not None and hasattr(checkpointer, "delete_thread"):
        for old_id in evicted:
            try:
                checkpointer.delete_thread(old_id)
            except Exception:  # noqa: BLE001 - 淘汰失败不影响当前会话
                pass
    return evicted


def stats() -> dict[str, int]:
    with _lock:
        return {"tracked": len(_threads), "evicted_total": _evicted_total}


def reset() -> None:
    global _evicted_total
    with _lock:
        _threads.clear()
        _evicted_total = 0
