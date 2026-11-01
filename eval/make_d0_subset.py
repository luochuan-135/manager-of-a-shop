"""生成 D0 验证集题号（不硬编码任何题号）。

读取 `eval/dataset/nl2sql_C5.jsonl` 与 `eval/split_C5_dev_holdout.json` 的 `dev` 列表：
- 行为分项：`case_type ∈ {no_data, clarify, default}`（可用 --case-types 覆盖）
- 回归子集：`dev_regression`（30 题 Q；可用 --no-regression 关闭）

输出：
1) 各 case_type 计数；
2) 逗号分隔的 `--ids` 串，可直接拼到：
   .venv\\Scripts\\python.exe eval\\run_eval_C5.py --split C5_dev --es-url http://localhost:9080 --ids <ids>

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\make_d0_subset.py
    .venv\\Scripts\\python.exe eval\\make_d0_subset.py --no-regression
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent

DEFAULT_DATASET = "eval/dataset/nl2sql_C5.jsonl"
DEFAULT_SPLIT_FILE = "eval/split_C5_dev_holdout.json"
DEFAULT_CASE_TYPES = "no_data,clarify,default"


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _load_dataset(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        text = line.strip()
        if not text:
            continue
        try:
            records.append(json.loads(text))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_no} JSON 解析失败: {exc}") from exc
    return records


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="生成 D0 验证集 --ids（动态读取，不硬编码题号）")
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--split-file", default=DEFAULT_SPLIT_FILE)
    parser.add_argument("--case-types", default=DEFAULT_CASE_TYPES,
                        help=f"逗号分隔，默认 {DEFAULT_CASE_TYPES}")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--include-regression", dest="include_regression", action="store_true",
                       help="并入 dev_regression（默认）")
    group.add_argument("--no-regression", dest="include_regression", action="store_false",
                       help="不并入 30 题 Q 回归子集")
    parser.set_defaults(include_regression=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    dataset_path = _resolve_path(args.dataset)
    split_path = _resolve_path(args.split_file)
    if not dataset_path.exists():
        print(f"[FAIL] 数据集不存在: {dataset_path}", file=sys.stderr)
        return 2
    if not split_path.exists():
        print(f"[FAIL] 划分文件不存在: {split_path}", file=sys.stderr)
        return 2

    records = _load_dataset(dataset_path)
    index = {str(record.get("id")): record for record in records}
    split = json.loads(split_path.read_text(encoding="utf-8"))
    dev = [str(item) for item in (split.get("dev") or [])]
    dev_regression = [str(item) for item in (split.get("dev_regression") or [])]
    if not dev:
        print(f"[FAIL] 划分文件缺少 dev 列表: {split_path}", file=sys.stderr)
        return 2

    wanted_types = {item.strip() for item in args.case_types.split(",") if item.strip()}
    unknown_in_split = [item for item in dev if item not in index]
    if unknown_in_split:
        print(f"[WARN] dev 中题号不在数据集内，已跳过: {unknown_in_split}", file=sys.stderr)
    regression_unknown = [item for item in dev_regression if item not in index]
    if regression_unknown:
        print(f"[WARN] dev_regression 中题号不在数据集内，已跳过: {regression_unknown}",
              file=sys.stderr)

    behavior_ids = [item for item in dev
                    if item in index and str(index[item].get("case_type")) in wanted_types]
    regression_ids = [item for item in dev_regression if item in index]

    selected: list[str] = []
    seen: set[str] = set()
    for item in dev:
        if item in index and str(index[item].get("case_type")) in wanted_types and item not in seen:
            selected.append(item)
            seen.add(item)
        elif args.include_regression and item in regression_ids and item not in seen:
            selected.append(item)
            seen.add(item)
    if args.include_regression:
        for item in regression_ids:
            if item not in seen:
                print(f"[WARN] dev_regression 题号 {item} 不在 dev 列表中，单独并入", file=sys.stderr)
                selected.append(item)
                seen.add(item)

    counts: dict[str, int] = {}
    for item in behavior_ids:
        case_type = str(index[item].get("case_type"))
        counts[case_type] = counts.get(case_type, 0) + 1

    print(f"dataset_case_type 计数：" + "，".join(f"{key}={value}" for key, value in sorted(counts.items())))
    print(f"回归子集 Q：{len(regression_ids)} 题（{'含' if args.include_regression else '不含'}）")
    print(f"合计：{len(selected)} 题")
    print(",".join(selected))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
