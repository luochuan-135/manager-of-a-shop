"""holdout 隔离检查。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/check_holdout_isolation.py
    .venv/Scripts/python.exe eval/check_holdout_isolation.py --report eval/reports/xxx.json

检查内容：
1. 静态扫描 `app/`、`prompts/`、`conf/` 是否出现 holdout 题号（如 Q005），发现即失败。
   - 扫描范围按 `eval/split_dev30_holdout20.json` 的 holdout 列表判定；
   - `eval/` 自身不在扫描范围内（划分文件与复核记录需要引用题号）。
2. `--report <json>`：断言报告 `meta.split == "dev30"`，且报告 cases 中不含 holdout 题号。

退出码：0 通过 / 1 失败。无参数时只做静态扫描。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent

DEFAULT_SPLIT = HERE / "split_dev30_holdout20.json"
DEFAULT_SCAN_DIRS = ("app", "prompts", "conf")

QUESTION_ID_RE = re.compile(r"\bQ\d{3}\b")
TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".yaml", ".yml", ".json", ".jsonl", ".jinja", ".j2",
    ".prompt", ".sql", ".toml", ".ini", ".cfg", ".html", ".ts", ".js", ".vue",
}


def load_split(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"[FAIL] 划分文件不存在: {path}（请先运行 eval/make_split.py）")
    return json.loads(path.read_text(encoding="utf-8"))


def scan_static(holdout: set[str]) -> list[str]:
    violations: list[str] = []
    for name in DEFAULT_SCAN_DIRS:
        root = PROJECT_ROOT / name
        if not root.exists():
            print(f"[SKIP] 目录不存在: {root}")
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError as e:  # noqa: PERF203
                violations.append(f"{path}: 读取失败 {e}")
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                hit = sorted(set(QUESTION_ID_RE.findall(line)) & holdout)
                if hit:
                    rel = path.relative_to(PROJECT_ROOT)
                    violations.append(f"{rel}:{lineno}: 出现 holdout 题号 {', '.join(hit)}")
    return violations


def check_report(path: Path, holdout: set[str]) -> list[str]:
    if not path.exists():
        return [f"报告不存在: {path}"]
    data = json.loads(path.read_text(encoding="utf-8"))
    problems: list[str] = []

    meta = data.get("meta") or {}
    split = meta.get("split")
    if split != "dev30":
        problems.append(f"报告 meta.split 应为 'dev30'，实际 {split!r}")

    ids: list[str] = []
    for rd in data.get("rounds") or []:
        for case in rd.get("cases") or []:
            if isinstance(case, dict) and case.get("id"):
                ids.append(case["id"])
    leaked = sorted(set(ids) & holdout)
    if leaked:
        problems.append(f"报告 cases 中出现 holdout 题号: {', '.join(leaked)}")
    if not ids:
        problems.append("报告 cases 为空，无法验证题目范围")

    print(f"报告: {path}")
    print(f"  meta.split={split!r}；cases 题数={len(ids)}；holdout 泄漏={len(leaked)}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="holdout 隔离检查")
    parser.add_argument("--split", type=Path, default=DEFAULT_SPLIT, help="划分文件路径")
    parser.add_argument("--report", type=Path, default=None, help="评测报告 JSON 路径")
    args = parser.parse_args()

    split_path = args.split if args.split.is_absolute() else (Path.cwd() / args.split)
    split_path = split_path.resolve()
    split = load_split(split_path)
    holdout = set(split.get("holdout") or [])
    if len(holdout) != 20:
        print(f"[FAIL] 划分文件 holdout 应为 20 题，实际 {len(holdout)}")
        return 1

    print(f"划分文件: {split_path}")
    print(f"holdout 题号: {' '.join(sorted(holdout))}")
    print(f"静态扫描范围: {', '.join(DEFAULT_SCAN_DIRS)}（排除 eval/）")

    violations = scan_static(holdout)
    problems: list[str] = []
    if violations:
        problems.extend(violations)
    else:
        print("[PASS] 静态扫描: app/prompts/conf 中未出现 holdout 题号")

    if args.report:
        report_path = args.report if args.report.is_absolute() else (Path.cwd() / args.report)
        problems.extend(check_report(report_path.resolve(), holdout))

    if problems:
        print(f"[FAIL] 共 {len(problems)} 个问题:")
        for p in problems:
            print(f"  - {p}")
        return 1

    print("[PASS] holdout 隔离检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
