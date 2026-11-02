import asyncio
import os
from pathlib import Path

from langchain.chat_models import init_chat_model

from app.config.app_config import app_config

model_name = app_config.llm.model_name


def _read_env_file_key() -> str:
    """兜底：从仓库根或 deploy/ 的 .env 读取 DEEPSEEK_API_KEY（.env 已被 gitignore）。"""
    for candidate in (Path(__file__).resolve().parents[2] / ".env",
                      Path(__file__).resolve().parents[2] / "deploy" / ".env"):
        if not candidate.is_file():
            continue
        for raw in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "DEEPSEEK_API_KEY" and v.strip():
                return v.strip().strip('"').strip("'")
    return ""


api_key = (app_config.llm.api_key or "").strip() or _read_env_file_key()

if not api_key:
    # 不打印任何密钥内容；缺失即失败，避免"半死不活"地对外提供服务
    raise RuntimeError(
        "DEEPSEEK_API_KEY is not set: export it as an environment variable "
        "or put DEEPSEEK_API_KEY=... into .env (repo root or deploy/.env)"
    )

llm = init_chat_model(model=model_name, api_key=api_key, temperature=0)

if __name__ == '__main__':
    async def test():
        print(await llm.ainvoke("中国的首都是哪里？"))


    print(asyncio.run(test()))
