"""B4 增量纠错路由单测：直接验证 route_after_validate 的四种状态。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/test_graph_correction.py
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agent.graph import MAX_CORRECTION_ATTEMPTS, route_after_validate  # noqa: E402

CASES = (
    ("无错误", {"error": None}, "execute_sql"),
    ("有错误+0次纠错", {"error": "Unknown column 'customer_idd'", "correction_attempts": 0}, "correct_sql"),
    ("有错误+1次纠错", {"error": "Table 'dw.dim_regions' doesn't exist", "correction_attempts": 1}, "correct_sql"),
    ("有错误+2次纠错", {"error": "You have an error in your SQL syntax", "correction_attempts": 2}, "execute_sql"),
)


def main() -> int:
    failures = 0
    print(f"MAX_CORRECTION_ATTEMPTS = {MAX_CORRECTION_ATTEMPTS}")
    for name, state, expected in CASES:
        actual = route_after_validate(state)
        ok = actual == expected
        failures += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: expected={expected} actual={actual}")
    print(f"结果：{len(CASES) - failures}/{len(CASES)} 通过")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
