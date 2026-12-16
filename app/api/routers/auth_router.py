"""最小可用登录入口：用共享的 APP_API_TOKEN 换取短期 HS256 JWT。

A08-005: 登录请求本身公开（/api/login 在 SecurityMiddleware 白名单中），
但必须提供环境变量 APP_API_TOKEN（hmac.compare_digest 常量时间比较，不回显/不日志），
成功才发 JWT；JWT 用同一 JWT_SECRET 签发，前端只拿 token，永远拿不到 JWT_SECRET。
未配置 APP_API_TOKEN / JWT_SECRET 时返回 503，绝不默认放行。
D02: SecurityMiddleware 在进入本路由前按客户端 IP 做有界滑动窗口限流
（默认 10 次 / 300 秒，超限 429 + Retry-After），限流先于 token 比较，不泄 token。
"""

from __future__ import annotations

import hmac
import os
import time

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.security_middleware import issue_token

auth_router = APIRouter(prefix="/api")

DEFAULT_JWT_EXPIRE_MINUTES = 120
LOGIN_SUBJECT = "api-token"


class LoginSchema(BaseModel):
    """支持 {"api_token": ...} 或 {"token": ...}（前端/curl 两个名字都可用）。"""
    api_token: str | None = None
    token: str | None = None


def _configured_token() -> str:
    return os.getenv("APP_API_TOKEN", "").strip()


def _jwt_ttl_minutes() -> int:
    try:
        ttl = int(os.getenv("JWT_EXPIRE_MINUTES", str(DEFAULT_JWT_EXPIRE_MINUTES)) or DEFAULT_JWT_EXPIRE_MINUTES)
    except ValueError:
        ttl = DEFAULT_JWT_EXPIRE_MINUTES
    return max(1, min(ttl, 24 * 60))


@auth_router.post("/login")
async def login(body: LoginSchema):
    expected = _configured_token()
    secret = os.getenv("JWT_SECRET", "").strip()
    if not expected or not secret:
        # 未配置凭据时不可登录，也不泄露具体缺哪一个环境变量。
        return JSONResponse({"detail": "login_not_configured"}, status_code=503)

    provided = (body.api_token or body.token or "").strip()
    # 重要：常量时间比较；无论长度多少都不提前 return。
    valid = hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))
    if not valid:
        return JSONResponse(
            {"detail": "invalid_credentials"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    ttl_minutes = _jwt_ttl_minutes()
    expires_in = ttl_minutes * 60
    token = issue_token(LOGIN_SUBJECT, secret, ttl_minutes=ttl_minutes)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "expires_at": int(time.time()) + expires_in,
    }
