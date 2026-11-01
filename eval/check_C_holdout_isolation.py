"""C holdout40 隔离检查。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/check_C_holdout_isolation.py
    .venv/Scripts/python.exe eval/check_C_holdout_isolation.py --report eval/reports/xxx.json

检查内容：
1. 划分文件自检：split_name=C_dev80_holdout40、holdout=40 且全部 C 开头、
   不含 Q001–Q050、dev/holdout 无交集、dataset sha256 与数据集文件一致。
2. 静态扫描 `app/`、`prompts/`、`conf/` 是否出现 C holdout 题号（如 C012），发现即失败。
3. `--report <json>`：断言报告 `meta.split == "C_holdout40"`、数据集 sha256 与划分一致，
   且报告 cases 中不含 dev 题号。
4. 禁止 C holdout 出现任何 Q 题号（本脚本会同时扫描 Q001–Q050 泄漏）。

退出码：0 通过 / 1 失败。无参数时只做划分自检与静态扫描。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent

DEFAULT_SPLIT = HERE / "split_C_dev80_holdout40.json"
DEFAULT_SCAN_DIRS = ("app", "prompts", "conf")
EXPECTED_SPLIT_NAME = "C_dev80_holdout40"
EXPECTED_REPORT_SPLIT = "C_holdout40"

QUESTION_ID_RE = re.compile(r"\b(C\d{3}|Q\d{3})\b")
TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".yaml", ".yml", ".json", ".jsonl", ".jinja", ".j2",
    ".prompt", ".sql", ".toml", ".ini", ".cfg", ".html", ".ts", ".js", ".vue",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_split(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"[FAIL] 划分文件不存在: {path}（请先运行 eval/make_C_split.py）")
    return json.loads(path.read_text(encoding="utf-8"))


def check_split(split: dict, split_path: Path) -> list[str]:
    problems: list[str] = []
    if split.get("split_name") != EXPECTED_SPLIT_NAME:
        problems.append(f"split_name 应为 {EXPECTED_SPLIT_NAME!r}，实际 {split.get('split_name')!r}")

    dev = split.get("dev") or []
    holdout = split.get("holdout") or []
    if len(dev) != 80:
        problems.append(f"dev 应为 80 题，实际 {len(dev)}")
    if len(holdout) != 40:
        problems.append(f"holdout 应为 40 题，实际 {len(holdout)}")

    q_in_holdout = sorted(i for i in holdout if str(i).startswith("Q"))
    if q_in_holdout:
        problems.append(f"C holdout 不得包含 Q 题号: {q_in_holdout}")
    non_c = sorted(i for i in holdout if not str(i).startswith("C"))
    if non_c:
        problems.append(f"C holdout 必须全部为 C 开头新题: {non_c}")

    overlap = sorted(set(dev) & set(holdout))
    if overlap:
        problems.append(f"dev 与 holdout 存在交集: {overlap}")

    recording_sha = split.get("dataset_sha256")
    dataset_rel = split.get("dataset") or "eval/dataset/nl2sql_C_120.jsonl"
    dataset_path = (PROJECT_ROOT / dataset_rel).resolve()
    if not dataset_path.exists():
        problems.append(f"数据集不存在: {dataset_path}")
    else:
        actual_sha = sha256_file(dataset_path)
        if actual_sha != recording_sha:
            problems.append(
                f"数据集 sha256 与划分记录不一致: 记录 {recording_sha}，实际 {actual_sha}"
            )

    print(f"划分文件: {split_path}")
    print(f"  dev={len(dev)} holdout={len(holdout)} dataset_sha256={recording_sha}")
    return problems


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
                    violations.append(f"{rel}:{lineno}: 出现 C holdout 题号 {', '.join(hit)}")
    return violations


def check_report(path: Path, split: dict) -> list[str]:
    if not path.exists():
        return [f"报告不存在: {path}"]
    data = json.loads(path.read_text(encoding="utf-8"))
    problems: list[str] = []

    meta = data.get("meta") or {}
    split_name = meta.get("split")
    if split_name != EXPECTED_REPORT_SPLIT:
        problems.append(f"报告 meta.split 应为 {EXPECTED_REPORT_SPLIT!r}，实际 {split_name!r}")

    dataset_meta = meta.get("dataset") or {}
    report_sha = dataset_meta.get("sha256") or meta.get("dataset_sha256")
    if report_sha != split.get("dataset_sha256"):
        problems.append(
            f"报告数据集 sha256 与划分不一致: 报告 {report_sha}，划分 {split.get('dataset_sha256')}"
        )

    ids: list[str] = []
    for rd in data.get("rounds") or []:
        for case in rd.get("cases") or []:
            if isinstance(case, dict) and case.get("id"):
                ids.append(case["id"])
    dev = set(split.get("dev") or [])
    leaked_dev = sorted(set(ids) & dev)
    if leaked_dev:
        problems.append(f"报告 cases 中出现 dev 题号: {', '.join(leaked_dev)}")
    leaked_q = sorted(i for i in ids if str(i).startswith("Q"))
    if leaked_q:
        problems.append(f"报告 cases 中出现 Q 题号: {', '.join(leaked_q)}")
    if not ids:
        problems.append("报告 cases 为空，无法验证题目范围")

    print(f"报告: {path}")
    print(
        f"  meta.split={split_name!r}；cases 题数={len(ids)}；"
        f"dev 泄漏={len(leaked_dev)}；Q 题号={len(leaked_q)}"
    )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="C holdout40 隔离检查")
    parser.add_argument("--split", type=Path, default=DEFAULT_SPLIT, help="划分文件路径")
    parser.add_argument("--report", type=Path, default=None, help="评测报告 JSON 路径")
    args = parser.parse_args()

    split_path = args.split if args.split.is_absolute() else (Path.cwd() / args.split)
    split_path = split_path.resolve()
    split = load_split(split_path)
    holdout = set(split.get("holdout") or [])

    problems = check_split(split, split_path)
    print(f"holdout 题号: {' '.join(sorted(holdout))}")
    print(f"静态扫描范围: {', '.join(DEFAULT_SCAN_DIRS)}（排除 eval/）")

    if holdout and not problems:
        violations = scan_static(holdout)
        if violations:
            problems.extend(violations)
        else:
            print("[PASS] 静态扫描: app/prompts/conf 中未出现 C holdout 题号")

    if args.report:
        report_path = args.report if args.report.is_absolute() else (Path.cwd() / args.report)
        problems.extend(check_report(report_path.resolve(), split))

    if problems:
        print(f"[FAIL] 共 {len(problems)} 个问题:")
        for p in problems:
            print(f"  - {p}")
        return 1

    print("[PASS] C holdout 隔离检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
