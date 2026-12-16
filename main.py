import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.agent.metrics_registry import runtime_metrics
from app.api.routers.auth_router import auth_router
from app.api.routers.chat_router import chat_router
from app.core import readiness
from app.core.lifespan import lifespan
from app.core.middleware import RequestIDMiddleware
from app.core.security_middleware import add_security_middleware

STATIC_DIR = Path(__file__).resolve().parent / "app" / "static"
SWAGGER_DIR = STATIC_DIR / "swagger_ui"

app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)

app.include_router(auth_router)
app.include_router(chat_router)

app.add_middleware(RequestIDMiddleware)

# B10：APP_ENV=prod 默认启用安全中间件（缺 JWT_SECRET 启动 fail-closed；显式 SECURITY_ENABLED=0 才关闭）
# dev/test 环境默认关闭，显式 SECURITY_ENABLED=1 才启用 JWT + 限流
_SECURITY_ON = add_security_middleware(app, app_env=os.getenv("APP_ENV", "prod"))

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/healthz", include_in_schema=False)
async def healthz():
    """存活探针（F-158）：只证明进程在、事件循环可响应，不做依赖探测。"""
    return {"status": "ok", "service": "data-agent"}


@app.get("/readyz", include_in_schema=False)
async def readyz():
    """就绪探针（T17）：实时探测依赖（超时+短缓存），失败返回 503。"""
    status_code, payload = await readiness.check_readiness(app.state)
    return JSONResponse(status_code=status_code, content=payload)


@app.get("/metrics", include_in_schema=False)
async def metrics():
    """T16：Prometheus 文本格式运行指标（节点 P50/P95、LLM calls/query、tokens/query 等）。"""
    return PlainTextResponse(runtime_metrics.render_prometheus(),
                             media_type="text/plain; version=0.0.4; charset=utf-8")


@app.get("/docs", include_in_schema=False)
async def swagger_ui_html():
    """离线 Swagger UI：所有静态资源由本服务提供，不依赖任何 CDN。"""
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} - Swagger UI",
        swagger_js_url="/static/swagger_ui/swagger-ui-bundle.js",
        swagger_css_url="/static/swagger_ui/swagger-ui.css",
        swagger_favicon_url="/static/swagger_ui/favicon-32x32.png",
        oauth2_redirect_url="/docs/oauth2-redirect",
    )


@app.get("/docs/oauth2-redirect", include_in_schema=False)
async def swagger_ui_oauth2_redirect():
    return FileResponse(SWAGGER_DIR / "oauth2-redirect.html", media_type="text/html")


@app.get("/docs/oauth2-redirect.js", include_in_schema=False)
async def swagger_ui_oauth2_redirect_js():
    """oauth2-redirect.html 内以相对路径引用同名 js，需在同级路由提供。"""
    return FileResponse(SWAGGER_DIR / "oauth2-redirect.js", media_type="text/javascript")
