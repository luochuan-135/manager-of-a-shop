"""T14 报告版本元数据：code_hash / config_hash / crawler_manifest_sha256。

所有哈希均为纯标准库、确定性计算，便于从同一工作树与配置复现报告 meta。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

# code_hash 覆盖实际参与推理/评测口径的源码与 prompt：
# - app/ 下 Python 源码（图、节点、仓储、配置模型等）
# - main.py
# - prompts/ 下全部 prompt 文件
# - 评测组装与口径模块（runner / 等价口径 / 指标 / 统计 / 本模块）
CODE_HASH_GLOBS: tuple[str, ...] = (
    "app/**/*.py",
    "main.py",
    "prompts/**/*",
    "eval/run_eval_C5.py",
    "eval/run_eval.py",
    "eval/run_eval_C.py",
    "eval/c_schema.py",
    "eval/metrics_util.py",
    "eval/stats_util.py",
    "eval/version_meta.py",
)

CRAWLER_MANIFEST_REL = "eval/crawlers/evidence/region_reference/manifest.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def code_hash_inputs(project_root: Path) -> list[Path]:
    """返回参与 code_hash 的文件列表（去重、按相对 POSIX 路径排序）。"""
    root = Path(project_root)
    found: dict[str, Path] = {}
    for pattern in CODE_HASH_GLOBS:
        for path in root.glob(pattern):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            found[rel] = path
    return [found[key] for key in sorted(found)]


def compute_code_hash(project_root: Path) -> str:
    """确定性代码哈希：对排序后的 (相对路径, 文件内容 sha256) 做 sha256。"""
    root = Path(project_root)
    digest = hashlib.sha256()
    for path in code_hash_inputs(root):
        rel = path.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(sha256_file(path).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def compute_config_hash(config_sha256: str | None, effective_config: dict[str, Any] | None) -> str:
    """配置哈希：合并配置文件 sha256 与本次生效配置（含 ablation/CLI 运行时开关）。"""
    payload = {
        "config_sha256": config_sha256,
        "effective_config": effective_config or {},
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def crawler_manifest_info(project_root: Path) -> dict[str, Any]:
    """返回爬虫证据 manifest 的相对路径、是否存在与 sha256。"""
    root = Path(project_root)
    path = root / CRAWLER_MANIFEST_REL
    exists = path.is_file()
    return {
        "path": CRAWLER_MANIFEST_REL,
        "exists": exists,
        "sha256": sha256_file(path) if exists else None,
    }
