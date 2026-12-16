import os
from pathlib import Path
from typing import Type, TypeVar, Union

from omegaconf import OmegaConf, DictConfig

T = TypeVar("T")


def _load_deploy_env() -> None:
    """A08-010: host eval/config 的默认凭据来自 deploy/.env（gitignored），不再写死在源码。

    仅补齐 os.environ 中缺失的 key；已经显式设置的 env 优先。
    """
    env_file = Path(__file__).resolve().parents[2] / "deploy" / ".env"
    try:
        text = env_file.read_text(encoding="utf-8-sig")
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip("\"").strip("'")


def load_config(schema_cls: Type[T], config_file: Path) -> T:
    _load_deploy_env()
    # 1. 创建 schema（用于校验）
    schema = OmegaConf.structured(schema_cls)

    # 2. 加载内容
    content = OmegaConf.load(config_file)

    # 3. 合并 + 校验
    conf = OmegaConf.merge(schema, content)

    # 4. 转为 dataclass 对象
    return OmegaConf.to_object(conf)
