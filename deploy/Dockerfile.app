# syntax=docker/dockerfile:1
# 应用镜像：data-agent FastAPI 服务
# 构建上下文必须是仓库根目录（main.py 所在目录），见 deploy/docker-compose.app.yaml
ARG PYTHON_VERSION=3.11

# ---------- 构建阶段：按 uv.lock 精确安装依赖 ----------
FROM python:${PYTHON_VERSION}-slim AS builder

# PyPI 源：pypi.org 与 tuna 在本网络环境超时/403，改用阿里云镜像（uv 读取该环境变量）
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple \
    UV_INDEX_URL=https://mirrors.aliyun.com/pypi/simple \
    PYTHONDONTWRITEBYTECODE=1

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# 在最终路径 /app 下建 venv：保证 uvicorn 等入口脚本的 shebang 指向 /app/.venv/bin/python，
# 拷贝到运行阶段后路径不变、可直接执行
WORKDIR /app

# 先只拷依赖清单，最大化层缓存；--frozen 保证与 uv.lock 完全一致
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# ---------- 运行阶段 ----------
FROM python:${PYTHON_VERSION}-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

# 非 root 运行（uid 10001）
RUN groupadd -g 10001 app \
    && useradd -u 10001 -g app -m -s /bin/bash app

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv

# 仅拷贝运行所需代码与配置；.venv、eval、logs 等不进镜像
COPY --chown=app:app main.py ./
COPY --chown=app:app app ./app
COPY --chown=app:app conf ./conf
COPY --chown=app:app prompts ./prompts

# 日志目录（logging.file.path=logs，相对于 WORKDIR /app）
RUN mkdir -p /app/logs && chown -R app:app /app/logs

USER app

# main.py 只定义 FastAPI 实例，没有 __main__ 入口，因此用 uvicorn 启动；
# 仓库内未硬编码端口，采用 FastAPI/uvicorn 默认 8000（与 eval/D3_PLAN.md 预留端口一致）。
EXPOSE 8000

# 应用未提供 /health 路由（仅 /api/query 与 FastAPI 默认 /docs），
# 因此健康检查只探测端口，避免编造不存在的健康路由。
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import socket; s=socket.create_connection(('127.0.0.1', 8000), 3); s.close()"]

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
