r"""在 kg conda 环境运行项目 08 的 eval 单测（F-155 的免安装运行入口）。

背景：当前机器 `D:\develop\Anaconda\Anaconda\envs\kg\python.exe` 有 pytest，
但缺 omegaconf / elasticsearch（pytest 收集阶段 5 个文件 ImportError）；项目自带
`.venv` 有这两个运行时依赖但没有 pytest。本脚本仅在缺包时把 `.venv` 的
site-packages 放到 sys.path 前面，然后调用 pytest —— 不安装、不联网、不改全局环境。

用法（在项目根或任意目录）：
    D:\develop\Anaconda\Anaconda\envs\kg\python.exe eval\run_tests.py
    D:\develop\Anaconda\Anaconda\envs\kg\python.exe eval\run_tests.py eval\test_sql_column_guard.py -q
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MISSING_DEPS = ("omegaconf", "elasticsearch", "sqlglot")


def _venv_site_packages() -> Path | None:
    """找到项目 .venv 的 site-packages（Windows / POSIX 两种布局）。"""
    candidates = [ROOT / ".venv" / "Lib" / "site-packages"]
    candidates += sorted((ROOT / ".venv" / "lib").glob("python*/site-packages"))
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def main() -> int:
    missing = [name for name in MISSING_DEPS if importlib.util.find_spec(name) is None]
    if missing:
        site = _venv_site_packages()
        if site is None:
            print("缺少依赖 %s，且未找到 .venv 的 site-packages；"
                  "可安装 pyproject 依赖后重试。" % ", ".join(missing), file=sys.stderr)
            return 2
        sys.path.insert(0, str(site))
        print("[run_tests] kg 环境缺少 %s → 临时借用 .venv: %s" % (", ".join(missing), site))

    import pytest  # 延迟到补完 sys.path 之后

    os.chdir(ROOT)
    args = sys.argv[1:] or ["eval", "-q"]
    return int(pytest.main(args))


if __name__ == "__main__":
    raise SystemExit(main())
