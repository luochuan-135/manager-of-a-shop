"""统一安全中间件：JWT Bearer 鉴权 + 限流（掌柜问数 API）。

设计目标
- 零外部依赖：HS256 用标准库 hmac/hashlib 实现，不引入 PyJWT；Redis 不可用时自动降级为进程内桶。
- 生产默认开启（B10）：APP_ENV=prod 且未显式设置 SECURITY_ENABLED=0 时强制挂载；缺 JWT_SECRET 直接抛错，
  绝不回退为开放。开发/测试环境默认关闭，只有显式 SECURITY_ENABLED=1 才启用。
- 失败关闭：Enabled 后，除白名单外所有路径必须携带合法 Token；缺失/过期/签名错一律 401，限流超阈值 429。

环境变量
- SECURITY_ENABLED=0            仅显式关闭（prod 默认启用）
- JWT_SECRET=...                签名密钥；启用后缺失一律 add_security_middleware 抛错
- JWT_EXPIRE_MINUTES=120        Token 有效期
- RATE_LIMIT_PER_MINUTE=60      每主体每分钟请求数
- LOGIN_RATE_LIMIT=10           /api/login 每客户端 IP 每窗口允许的 POST 请求数
- LOGIN_RATE_WINDOW_SECONDS=300 /api/login 滑动窗口秒数
- LOGIN_RATE_MAX_CLIENTS=4096   登录限流内存桶最多跟踪的客户端 IP 数（有界）
- TRUST_PROXY=0                 仅当置 1 时信任 X-Forwarded-For 首个 IP
- REDIS_URL=redis://...         限流存储（可选；不可用降级内存桶）
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import math
import os
import threading
import time
from collections import OrderedDict, deque
from typing import Any, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

EXEMPT_EXACT = {"/", "/healthz", "/readyz", "/metrics", "/docs", "/openapi.json", "/docs/oauth2-redirect", "/api/login"}
EXEMPT_PREFIXES = ("/static",)
DOC_PATHS = {"/docs", "/openapi.json", "/docs/oauth2-redirect", "/redoc"}


def _docs_exempt() -> bool:
    """F-159：API 文档只在 dev/test 放行；prod 必须带 token。"""
    return os.getenv("APP_ENV", "prod").strip().lower() in {"dev", "development", "test", "local"}


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def issue_token(subject: str, secret: str, ttl_minutes: int = 120) -> str:
    """签发 HS256 Token（最小实现，仅含 sub/iat/exp）。"""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"sub": subject, "iat": now, "exp": now + int(ttl_minutes) * 60}
    segments = [
        _b64encode(json.dumps(header, separators=(",", ":")).encode()),
        _b64encode(json.dumps(payload, separators=(",", ":")).encode()),
    ]
    signing_input = ".".join(segments).encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    segments.append(_b64encode(sig))
    return ".".join(segments)


def verify_token(token: str, secret: str) -> dict[str, Any] | None:
    """校验 HS256 Token；合法返回 payload，否则返回 None（不区分失败原因，避免 oracle）。"""
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64decode(sig_b64)):
            return None
        header = json.loads(_b64decode(header_b64))
        if header.get("alg") != "HS256":
            return None
        payload = json.loads(_b64decode(payload_b64))
        exp = int(payload.get("exp", 0))
        if exp <= int(time.time()):
            return None
        if not payload.get("sub"):
            return None
        return payload
    except Exception:  # noqa: BLE001 - 任何解析失败都视为非法
        return None


def _client_ip(request: Request, trust_proxy: bool) -> str:
    if trust_proxy:
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class InMemoryBucket:
    """进程内滑动窗口计数（单副本/降级用）。"""

    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window: float = 60.0) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < window]
            if len(hits) >= limit:
                retry_after = max(1, int(window - (now - hits[0])))
                self._hits[key] = hits
                return False, retry_after
            hits.append(now)
            self._hits[key] = hits
            return True, 0


class LoginAttemptLimiter:
    """有界、按客户端 IP 的 /api/login 滑动窗口限流（进程内，不依赖 JWT）。"""

    def __init__(self, limit: int = 10, window_seconds: float = 300.0,
                 max_clients: int = 4096) -> None:
        self.limit = max(int(limit), 1)
        self.window_seconds = max(float(window_seconds), 1.0)
        self.max_clients = max(int(max_clients), 1)
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            hits = self._hits.get(key)
            if hits is not None:
                while hits and now - hits[0] >= self.window_seconds:
                    hits.popleft()
            if hits is not None and len(hits) >= self.limit:
                retry_after = max(1, int(math.ceil(self.window_seconds - (now - hits[0]))))
                self._hits.move_to_end(key)
                return False, retry_after
            if hits is None:
                # 有界：最多跟踪 max_clients 个 IP，满时淘汰最久未访问的 key。
                if len(self._hits) >= self.max_clients:
                    self._hits.popitem(last=False)
                hits = deque()
                self._hits[key] = hits
            hits.append(now)
            self._hits.move_to_end(key)
            return True, 0

    @property
    def tracked_clients(self) -> int:
        with self._lock:
            return len(self._hits)


class RedisBucket:
    """Redis 固定窗口计数（INCR + EXPIRE）；异常时放行（fail-open），不让限流存储拖垮业务。"""

    def __init__(self, url: str) -> None:
        import redis  # 延迟导入，未启用限流时不要求安装

        self._client = redis.Redis.from_url(url, socket_timeout=1.0, socket_connect_timeout=1.0)
        self._client.ping()  # 初始化即探活，失败则外层降级为内存桶

    def allow(self, key: str, limit: int, window: float = 60.0) -> tuple[bool, int]:
        bucket = f"rl:{time.strftime('%Y%m%d%H%M')}:{key}"
        try:
            pipe = self._client.pipeline()
            pipe.incr(bucket)
            pipe.expire(bucket, int(window) + 1)
            count = int(pipe.execute()[0])
            if count > limit:
                ttl = int(self._client.ttl(bucket))
                return False, max(1, ttl if ttl > 0 else int(window))
            return True, 0
        except Exception:  # noqa: BLE001 - 限流存储故障不阻断业务
            logger.warning("Redis 限流不可用，放行本次请求", exc_info=True)
            return True, 0


class SecurityMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: Any,
        secret: str,
        enabled: bool,
        rate_limit_per_minute: int = 60,
        redis_url: str = "",
        trust_proxy: bool = False,
        exempt_paths: set[str] | None = None,
        login_rate_limit: int = 10,
        login_rate_window_seconds: float = 300.0,
        login_rate_max_clients: int = 4096,
    ) -> None:
        super().__init__(app)
        self.secret = secret
        self.enabled = enabled
        self.rate_limit_per_minute = max(int(rate_limit_per_minute), 1)
        self.trust_proxy = trust_proxy
        self.exempt_exact = set(EXEMPT_EXACT) | (exempt_paths or set())
        self.bucket: Callable[[str, int, float], tuple[bool, int]] = InMemoryBucket().allow
        if redis_url:
            try:
                self.bucket = RedisBucket(redis_url).allow
            except Exception:  # noqa: BLE001 - 无 Redis 客户端时降级
                logger.warning("Redis 限流初始化失败，降级内存桶", exc_info=True)
        self._lru = InMemoryBucket()  # 无 Redis 时使用；有 Redis 时也保留兜底
        self.login_limiter = LoginAttemptLimiter(
            limit=login_rate_limit,
            window_seconds=login_rate_window_seconds,
            max_clients=login_rate_max_clients,
        )

    async def dispatch(self, request: Request, call_next):
        if not self.enabled:
            return await call_next(request)

        path = request.url.path
        is_docs = path in DOC_PATHS or path.startswith(("/docs/", "/redoc"))
        if request.method == "OPTIONS" or path.startswith(EXEMPT_PREFIXES):
            return await call_next(request)
        if path == "/api/login" and request.method == "POST":
            # D02: /api/login 在鉴权前 exempt，因此它自己必须有不依赖 JWT 的限流。
            # 仅当 TRUST_PROXY 开启时才采用 X-Forwarded-For 首段，否则用 socket peer IP。
            client_ip = _client_ip(request, self.trust_proxy)[:128]
            allowed, retry_after = self.login_limiter.allow(client_ip)
            if not allowed:
                return JSONResponse(
                    {"detail": "login rate limit exceeded"},
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                )
        if path in self.exempt_exact and not (is_docs and not _docs_exempt()):
            return await call_next(request)

        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        claims = verify_token(token, self.secret) if token else None
        if claims is None:
            return JSONResponse(
                {"detail": "unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )

        subject = str(claims["sub"])
        allowed, retry_after = self.bucket(subject, self.rate_limit_per_minute, 60.0)
        if not allowed:
            return JSONResponse(
                {"detail": "rate limit exceeded"},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )

        request.state.claims = claims
        response = await call_next(request)
        response.headers.setdefault("X-Auth-Subject", subject)
        return response


def add_security_middleware(app: Any, *, app_env: str = "", config: Any = None) -> bool:
    """按环境变量挂载中间件；返回是否启用。生产缺 JWT_SECRET 直接抛错。"""
    get = (lambda name: getattr(config, name)) if config is not None else (lambda name: None)
    env = (app_env or os.getenv("APP_ENV", "dev")).lower()
    raw_enabled = os.getenv("SECURITY_ENABLED", get("SECURITY_ENABLED"))
    if raw_enabled is None:
        # B10：生产默认启用，缺密钥则启动失败；不允许因为没配开关而裸奔。
        enabled = env in {"prod", "production"}
    else:
        enabled = str(raw_enabled).strip().lower() in {"1", "true", "yes", "on"}
    if not enabled:
        logger.warning("SECURITY_ENABLED 未开启：/api/query 等接口无鉴权；上生产前必须开启")
        return False

    secret = (os.getenv("JWT_SECRET") or get("JWT_SECRET") or "").strip()
    if not secret:
        # 不再提供已知的 dev 默认签名密钥；任何已启用安全中间件的环境缺密钥都 fail-closed。
        raise RuntimeError("已启用安全中间件但未设置 JWT_SECRET：拒绝启动（fail-closed）")

    app.add_middleware(
        SecurityMiddleware,
        secret=secret,
        enabled=True,
        rate_limit_per_minute=int(os.getenv("RATE_LIMIT_PER_MINUTE", get("RATE_LIMIT_PER_MINUTE") or 60)),
        redis_url=(os.getenv("REDIS_URL") or get("REDIS_URL") or ""),
        trust_proxy=str(os.getenv("TRUST_PROXY", get("TRUST_PROXY") or "0")).lower() in {"1", "true", "yes", "on"},
        login_rate_limit=int(os.getenv("LOGIN_RATE_LIMIT", get("LOGIN_RATE_LIMIT") or 10)),
        login_rate_window_seconds=float(os.getenv("LOGIN_RATE_WINDOW_SECONDS", get("LOGIN_RATE_WINDOW_SECONDS") or 300)),
        login_rate_max_clients=int(os.getenv("LOGIN_RATE_MAX_CLIENTS", get("LOGIN_RATE_MAX_CLIENTS") or 4096)),
    )
    logger.info("安全中间件已启用（JWT + 限流 %s/min，登录 %s 次/%ss/IP）",
                os.getenv("RATE_LIMIT_PER_MINUTE", "60"), os.getenv("LOGIN_RATE_LIMIT", "10"),
                os.getenv("LOGIN_RATE_WINDOW_SECONDS", "300"))
    return True
