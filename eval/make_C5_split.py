"""生成 C5 阶段 dev60 / holdout30 分层划分。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/make_C5_split.py
    .venv/Scripts/python.exe eval/make_C5_split.py --seed 20261029

规则：
1. dev60 = 30 道 Q 回归子集（全部进入 dev）+ 30 道 C5B 新题
   （default 8 / clarify 8 / no_data 7 / non_sql 7，其中多轮 3）。
2. holdout30 = 30 道 C5B 新题（default 7 / clarify 7 / no_data 8 / non_sql 8，其中多轮 3）。
3. holdout 全部为 C5B 新题，不含任何 Q 或 C4 题号；dev/holdout 无交集。
4. 多轮题共 6 道（default/clarify/no_data 各 2），dev 与 holdout 各 1 道/类。
5. 固定 seed，结果可复现；输出 split JSON 及其 sha256。
6. 本脚本只划分，不运行任何评测；C5 holdout 未运行。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DATASET = HERE / "dataset" / "nl2sql_C5.jsonl"
DEFAULT_OUTPUT = HERE / "split_C5_dev_holdout.json"
DEFAULT_SEED = 20261029

SPLIT_NAME = "C5_dev60_holdout30"
SQL_CATEGORIES = (
    "single_table", "multi_join", "aggregation", "sorting", "time_filter", "nested_subquery",
)
CASE_TYPES = ("default", "clarify", "no_data", "non_sql")
DEV_QUOTAS = {"default": 8, "clarify": 8, "no_data": 7, "non_sql": 7}
HOLDOUT_QUOTAS = {"default": 7, "clarify": 7, "no_data": 8, "non_sql": 8}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_records(path: Path) -> list[dict]:
    records = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as e:  # noqa: PERF203
            raise SystemExit(f"[FAIL] 数据集第 {lineno} 行 JSON 解析失败: {e}")
    return records


def counts(ids: list[str], by_id: dict[str, dict]) -> dict:
    case_type = Counter(by_id[i]["case_type"] for i in ids)
    behavior = Counter(by_id[i]["expected_behavior"] for i in ids)
    category = Counter(by_id[i]["category"] for i in ids)
    multi = Counter(
        by_id[i]["case_type"] for i in ids if by_id[i].get("turns")
    )
    return {
        "total": len(ids),
        "case_type": {k: case_type.get(k, 0) for k in ("regression",) + CASE_TYPES},
        "behavior": {k: behavior.get(k, 0) for k in ("answer", "default", "clarify", "no_data", "non_sql")},
        "category": {k: category.get(k, 0) for k in SQL_CATEGORIES + ("none",)},
        "multi_turn": {k: multi.get(k, 0) for k in CASE_TYPES},
        "multi_turn_total": sum(multi.values()),
    }


def build_split(records: list[dict], seed: int) -> tuple[list[str], list[str], list[str]]:
    if len(records) != 90:
        raise SystemExit(f"[FAIL] 数据集应为 90 条，实际 {len(records)}")
    by_id = {r["id"]: r for r in records}
    if len(by_id) != len(records):
        raise SystemExit("[FAIL] 数据集存在重复题号")

    regression = sorted(i for i in by_id if i.startswith("Q"))
    new_ids = sorted(i for i in by_id if i.startswith("C5B"))
    if len(regression) != 30:
        raise SystemExit(f"[FAIL] 回归题应为 30，实际 {len(regression)}")
    if len(new_ids) != 60:
        raise SystemExit(f"[FAIL] C5B 新题应为 60，实际 {len(new_ids)}")

    rng = random.Random(seed)
    dev_new: list[str] = []

    for case_type in ("default", "clarify", "no_data"):
        multi = [i for i in new_ids if by_id[i]["case_type"] == case_type and by_id[i].get("turns")]
        singles = [i for i in new_ids if by_id[i]["case_type"] == case_type and not by_id[i].get("turns")]
        if len(multi) != 2:
            raise SystemExit(f"[FAIL] {case_type} 多轮题应为 2，实际 {len(multi)}")
        rng.shuffle(multi)
        dev_new.append(multi[0])
        need_single = DEV_QUOTAS[case_type] - 1
        rng.shuffle(singles)
        if len(singles) < need_single:
            raise SystemExit(f"[FAIL] {case_type} 单轮候选不足: {len(singles)} < {need_single}")
        dev_new.extend(singles[:need_single])

    non_sql_singles = [i for i in new_ids if by_id[i]["case_type"] == "non_sql"]
    rng.shuffle(non_sql_singles)
    dev_new.extend(non_sql_singles[:DEV_QUOTAS["non_sql"]])

    dev_new = sorted(dev_new)
    holdout = sorted(set(new_ids) - set(dev_new))
    dev = sorted(regression) + dev_new

    # 断言配额
    for case_type, quota in DEV_QUOTAS.items():
        actual = sum(1 for i in dev_new if by_id[i]["case_type"] == case_type)
        if actual != quota:
            raise SystemExit(f"[FAIL] dev {case_type} 应为 {quota}，实际 {actual}")
    for case_type, quota in HOLDOUT_QUOTAS.items():
        actual = sum(1 for i in holdout if by_id[i]["case_type"] == case_type)
        if actual != quota:
            raise SystemExit(f"[FAIL] holdout {case_type} 应为 {quota}，实际 {actual}")

    if len(dev) != 60 or len(holdout) != 30:
        raise SystemExit(f"[FAIL] dev={len(dev)} holdout={len(holdout)} 数量异常")
    if set(dev) & set(holdout):
        raise SystemExit("[FAIL] dev 与 holdout 存在交集")
    if not all(i.startswith("C5B") for i in holdout):
        raise SystemExit("[FAIL] holdout 必须全部为 C5B 新题")

    # 多轮：dev/holdout 各 3 道，且 default/clarify/no_data 各 1
    for split_name, ids in (("dev", dev_new), ("holdout", holdout)):
        multi_ids = [i for i in ids if by_id[i].get("turns")]
        if len(multi_ids) != 3:
            raise SystemExit(f"[FAIL] {split_name} 多轮题应为 3，实际 {len(multi_ids)}")
        for case_type in ("default", "clarify", "no_data"):
            n = sum(1 for i in multi_ids if by_id[i]["case_type"] == case_type)
            if n != 1:
                raise SystemExit(f"[FAIL] {split_name} 多轮 {case_type} 应为 1，实际 {n}")

    return dev, dev_new, holdout


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 C5 dev60 / holdout30 划分")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()

    dataset_path = args.dataset if args.dataset.is_absolute() else (Path.cwd() / args.dataset)
    dataset_path = dataset_path.resolve()
    output_path = args.output if args.output.is_absolute() else (Path.cwd() / args.output)
    output_path = output_path.resolve()

    if not dataset_path.exists():
        print(f"[FAIL] 数据集不存在: {dataset_path}")
        return 1

    records = load_records(dataset_path)
    by_id = {r["id"]: r for r in records}
    dev, dev_new, holdout = build_split(records, args.seed)

    dev_counts = counts(dev, by_id)
    holdout_counts = counts(holdout, by_id)
    dataset_sha = sha256_file(dataset_path)

    risk_notes = [
        "C5 holdout30 单题权重 3.3pp（1/30≈3.3pp）；任何 1 题翻转都会显著影响整体指标。",
        "行为类题少时单题权重更高：holdout 内 default 7 题（14.3pp/题）、clarify 7 题（14.3pp/题）、"
        "no_data 8 题（12.5pp/题）、non_sql 8 题（12.5pp/题）。",
        "holdout30 全部为 C5B 新题，不含 Q 回归题号，也不含 C4 holdout40 / B5 holdout20 题号。",
        "holdout 多轮题 3 道（default/clarify/no_data 各 1），只作行为层验收；多轮仍为历史注入，不是 session/checkpointer。",
        "dev60 含 30 道 Q 回归题（已用于 C3 调参），回归题只用于回答能力不退化检查，不作 holdout。",
        "划分固定 seed，但题内难度仍有差异；dev60 与 holdout30 的行为分项不可直接相减解释为优化收益。",
        "C5 holdout 本轮零运行：C5-0 只做数据集/协议/隔离/版本锁，不运行 C5 dev 或 holdout。",
    ]

    payload = {
        "split_name": SPLIT_NAME,
        "dataset_path": str(dataset_path),
        "dataset": "eval/dataset/nl2sql_C5.jsonl",
        "dataset_sha256": dataset_sha,
        "seed": args.seed,
        "strategy": (
            "stratified_by_case_type_with_multi_turn_quotas; "
            "dev60=30Q_regression + 30 C5B(default8/clarify8/no_data7/non_sql7, multi3); "
            "holdout30=30 C5B(default7/clarify7/no_data8/non_sql8, multi3); holdout_all_C5B"
        ),
        "dev": dev,
        "dev_regression": [i for i in dev if i.startswith("Q")],
        "dev_new": dev_new,
        "holdout": holdout,
        "counts": {"dev": dev_counts, "holdout": holdout_counts},
        "coverage": {
            "holdout_case_types": sorted({by_id[i]["case_type"] for i in holdout}),
            "holdout_sql_categories": sorted(
                {by_id[i]["category"] for i in holdout} & set(SQL_CATEGORIES)
            ),
            "holdout_other_categories": sorted(
                {by_id[i]["category"] for i in holdout} - set(SQL_CATEGORIES)
            ),
            "holdout_behaviors": sorted({by_id[i]["expected_behavior"] for i in holdout}),
            "holdout_multi_turn_ids": [i for i in holdout if by_id[i].get("turns")],
            "holdout_all_c5b": all(i.startswith("C5B") for i in holdout),
            "holdout_contains_q_ids": sorted(i for i in holdout if i.startswith("Q")),
        },
        "risk_notes": risk_notes,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    split_hash = sha256_file(output_path)
    output_path.with_suffix(".sha256").write_text(
        f"{split_hash}  {output_path.name}\n", encoding="utf-8", newline="\n"
    )

    print(f"数据集: {dataset_path}")
    print(f"数据集 sha256: {dataset_sha}")
    print(f"seed: {args.seed}")
    print(f"split: {SPLIT_NAME}")
    print(f"dev({len(dev)}) = 回归 {dev_counts['case_type']['regression']} + 新题 {len(dev_new)}")
    print(f"holdout({len(holdout)}): {' '.join(holdout)}")
    print("counts:")
    for split in ("dev", "holdout"):
        c = payload["counts"][split]
        cells = " ".join(f"{k}={v}" for k, v in c["case_type"].items())
        print(f"  {split:<8} {cells} multi_turn={c['multi_turn_total']}")
    print(f"holdout 六类覆盖: {' '.join(payload['coverage']['holdout_sql_categories'])}")
    print(f"输出: {output_path}")
    print(f"划分文件 sha256: {split_hash}")
    print("[PASS] C5 dev60 / holdout30 划分完成（holdout 未运行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
