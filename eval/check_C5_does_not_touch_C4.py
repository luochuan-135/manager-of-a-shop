"""C5 与 C4 / B5 holdout 隔离检查。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/check_C5_does_not_touch_C4.py

检查内容：
1. C5 划分自检：split_name=C5_dev60_holdout30、dev=60、holdout=30、
   holdout 全部 C5B 开头且不含 Q 题号、dev/holdout 无交集、
   dataset sha256 与数据集文件一致、split 的 sha256 记录文件一致。
2. 冻结对照：从 `split_dev30_holdout20.json` 与 `split_C_dev80_holdout40.json`
   动态读取 B5 holdout20 / C4 holdout40 题号（不在本脚本硬编码题号），
   断言 C5 holdout 与二者无交集。
3. 静态扫描 C5 数据集/split/协议/复核/代码，出现 C4 holdout40 或 B5 holdout20
   题号即失败。
4. 断言 holdout 行为类分布：default 7 / clarify 7 / no_data 8 / non_sql 8，
   多轮 3 题（default/clarify/no_data 各 1）。

退出码：0 通过 / 1 失败。本脚本不运行任何评测。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent

C5_SPLIT = HERE / "split_C5_dev_holdout.json"
C5_DATASET = HERE / "dataset" / "nl2sql_C5.jsonl"
B5_SPLIT = HERE / "split_dev30_holdout20.json"
C4_SPLIT = HERE / "split_C_dev80_holdout40.json"

SCAN_FILES = (
    C5_DATASET,
    C5_SPLIT,
    HERE / "split_C5_dev_holdout.sha256",
    HERE / "validate_dataset_C5.py",
    HERE / "make_C5_split.py",
    HERE / "check_C5_does_not_touch_C4.py",
    HERE / "C5_HOLDOUT_PROTOCOL.md",
    HERE / "C5_review_round1.md",
    HERE / "C5_VERSION_LOCK.json",
    HERE / "C5_BOOT_CHECK.md",
)

EXPECTED_SPLIT_NAME = "C5_dev60_holdout30"
EXPECTED_DEV = 60
EXPECTED_HOLDOUT = 30
EXPECTED_HOLDOUT_CASE = {"default": 7, "clarify": 7, "no_data": 8, "non_sql": 8}
QUESTION_ID_RE = re.compile(r"\b(Q\d{3}|C\d{3})\b")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"[FAIL] 文件不存在: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_records(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]


def check_split(split: dict, records: list[dict], forbidden: set[str]) -> list[str]:
    problems: list[str] = []
    if split.get("split_name") != EXPECTED_SPLIT_NAME:
        problems.append(
            f"split_name 应为 {EXPECTED_SPLIT_NAME!r}，实际 {split.get('split_name')!r}"
        )

    dev = split.get("dev") or []
    holdout = split.get("holdout") or []
    if len(dev) != EXPECTED_DEV:
        problems.append(f"dev 应为 {EXPECTED_DEV} 题，实际 {len(dev)}")
    if len(holdout) != EXPECTED_HOLDOUT:
        problems.append(f"holdout 应为 {EXPECTED_HOLDOUT} 题，实际 {len(holdout)}")

    if not all(str(i).startswith("C5B") for i in holdout):
        problems.append("holdout 必须全部为 C5B 新题")
    q_in_holdout = sorted(i for i in holdout if str(i).startswith("Q"))
    if q_in_holdout:
        problems.append(f"holdout 不得包含 Q 题号: {q_in_holdout}")
    overlap = sorted(set(dev) & set(holdout))
    if overlap:
        problems.append(f"dev 与 holdout 存在交集: {overlap}")

    leaked_forbidden = sorted(set(holdout) & forbidden)
    if leaked_forbidden:
        problems.append(f"holdout 出现 C4 holdout40 / B5 holdout20 题号: {leaked_forbidden}")

    by_id = {r["id"]: r for r in records}
    case_counts = {
        ct: sum(1 for i in holdout if by_id.get(i, {}).get("case_type") == ct)
        for ct in EXPECTED_HOLDOUT_CASE
    }
    if case_counts != EXPECTED_HOLDOUT_CASE:
        problems.append(f"holdout 四类分布应为 {EXPECTED_HOLDOUT_CASE}，实际 {case_counts}")
    multi = [i for i in holdout if by_id.get(i, {}).get("turns")]
    if len(multi) != 3:
        problems.append(f"holdout 多轮题应为 3，实际 {len(multi)}")
    for ct in ("default", "clarify", "no_data"):
        n = sum(1 for i in multi if by_id.get(i, {}).get("case_type") == ct)
        if n != 1:
            problems.append(f"holdout 多轮 {ct} 应为 1，实际 {n}")

    dataset_sha = split.get("dataset_sha256")
    if not C5_DATASET.exists():
        problems.append(f"数据集不存在: {C5_DATASET}")
    else:
        actual = sha256_file(C5_DATASET)
        if actual != dataset_sha:
            problems.append(f"dataset sha256 与划分记录不一致: 记录 {dataset_sha}，实际 {actual}")

    sha_record = C5_SPLIT.with_suffix(".sha256")
    if not sha_record.exists():
        problems.append(f"缺少 split sha256 记录: {sha_record}")
    else:
        recorded = sha_record.read_text(encoding="utf-8").split()[0]
        actual_split = sha256_file(C5_SPLIT)
        if recorded != actual_split:
            problems.append(f"split sha256 记录不一致: 记录 {recorded}，实际 {actual_split}")

    print(f"划分文件: {C5_SPLIT}")
    print(
        f"  split_name={split.get('split_name')!r} dev={len(dev)} holdout={len(holdout)} "
        f"dataset_sha256={dataset_sha}"
    )
    print(f"  holdout 四类分布: {case_counts}；多轮 {len(multi)}: {' '.join(multi)}")
    print(f"  split sha256={sha256_file(C5_SPLIT)}")
    return problems


def scan_static(forbidden: set[str]) -> list[str]:
    violations: list[str] = []
    for path in SCAN_FILES:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            hit = sorted(set(QUESTION_ID_RE.findall(line)) & forbidden)
            if hit:
                violations.append(f"{path.relative_to(PROJECT_ROOT)}:{lineno}: 出现 {', '.join(hit)}")
    return violations


def main() -> int:
    split = load_json(C5_SPLIT)
    records = load_records(C5_DATASET)
    b5_holdout = set(load_json(B5_SPLIT).get("holdout") or [])
    c4_holdout = set(load_json(C4_SPLIT).get("holdout") or [])
    forbidden = b5_holdout | c4_holdout

    print(f"B5 holdout20: {len(b5_holdout)} 题；C4 holdout40: {len(c4_holdout)} 题（动态读取，不硬编码）")
    print(f"C5 数据集: {len(records)} 条")

    problems = check_split(split, records, forbidden)
    if not problems:
        violations = scan_static(forbidden)
        if violations:
            problems.extend(violations)
        else:
            print(f"[PASS] 静态扫描: {'、'.join(p.name for p in SCAN_FILES if p.exists())} 未出现 C4/B5 holdout 题号")

    if problems:
        print(f"[FAIL] 共 {len(problems)} 个问题:")
        for p in problems:
            print(f"  - {p}")
        return 1

    print("[PASS] C5 与 C4/B5 holdout 隔离检查通过（C5 holdout 未运行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
