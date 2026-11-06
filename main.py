from pathlib import Path

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routers.chat_router import chat_router
from app.core.lifespan import lifespan
from app.core.middleware import RequestIDMiddleware

STATIC_DIR = Path(__file__).resolve().parent / "app" / "static"
SWAGGER_DIR = STATIC_DIR / "swagger_ui"

app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)

app.include_router(chat_router)

app.add_middleware(RequestIDMiddleware)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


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
