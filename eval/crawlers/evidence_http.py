"""公开数据抓取的 HTTP 证据层：固定 UA、超时、有界重试、异常记录（无登录/验证码绕过）。

支持 opener/sleep 注入，便于离线故障注入测试。
"""
from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

DEFAULT_USER_AGENT = "manager-of-a-shop-data-agent/0.1 (public-data-research; python-urllib)"
DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_SLEEP_SECONDS = 0.5
DEFAULT_ACCEPT = "application/vnd.github+json"
TZ = timezone(timedelta(hours=8))


class FetchError(RuntimeError):
    """抓取在重试耗尽后失败。"""


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def request_json(url: str, *, errors: list[dict], opener: Callable[..., Any] | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 max_retries: int = DEFAULT_MAX_RETRIES,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS,
                 sleep_seconds: float = DEFAULT_SLEEP_SECONDS,
                 headers: dict[str, str] | None = None) -> tuple[Any, dict[str, str]]:
    """GET JSON；429/503/超时/断连/非法 JSON 均按次数退避重试并记录 errors。"""
    if max_retries < 1:
        raise ValueError("max_retries must be >= 1")
    opener = opener or urllib.request.urlopen
    request_headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": DEFAULT_ACCEPT}
    if headers:
        request_headers.update(headers)
    last_err: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            req = urllib.request.Request(url, headers=request_headers)
            with opener(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
                raw_text = raw_bytes.decode("utf-8") if isinstance(raw_bytes, (bytes, bytearray)) else str(raw_bytes)
                payload = json.loads(raw_text)
                resp_headers = getattr(resp, "headers", None) or {}
                status = getattr(resp, "status", None) or (
                    resp_headers.get("status") if hasattr(resp_headers, "get") else None
                )
                meta = {
                    "status": str(status if status is not None else "200"),
                    "etag": str(resp_headers.get("ETag", "")) if hasattr(resp_headers, "get") else "",
                    "x-ratelimit-remaining": str(resp_headers.get("X-RateLimit-Remaining", ""))
                    if hasattr(resp_headers, "get") else "",
                    "content_type": str(resp_headers.get("Content-Type", ""))
                    if hasattr(resp_headers, "get") else "",
                }
                sleep(sleep_seconds)
                return payload, meta
        except Exception as exc:  # noqa: BLE001 - 统一转为可审计失败尝试
            last_err = exc
            errors.append({
                "url": url,
                "attempt": attempt,
                "time": now_iso(),
                "error": f"{type(exc).__name__}: {exc}",
            })
            if attempt < max_retries:
                sleep(sleep_seconds * (2 ** attempt))
    raise FetchError(f"GET failed after {max_retries} attempts: {url}: {last_err}") from last_err
