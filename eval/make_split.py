"""生成 dev30 / holdout20 分层划分。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/make_split.py
    .venv/Scripts/python.exe eval/make_split.py --seed 20261028

规则：
1. 分层抽样，各 category 的 dev/holdout 配额固定（见 STRATA）。
2. 已知失败题 Q030 / Q032 / Q048 强制进入 dev。
3. 固定 seed，结果可复现。
4. 输出 eval/split_dev30_holdout20.json，并把该文件的 sha256 写入
   eval/split_dev30_holdout20.sha256（内容 `hash  filename`）。

注意：本脚本只划分，不运行评测；holdout20 在本阶段零运行。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent

DEFAULT_DATASET = HERE / "dataset" / "nl2sql_dev_50.jsonl"
DEFAULT_OUTPUT = HERE / "split_dev30_holdout20.json"
DEFAULT_SEED = 20261028

# category -> (dev 配额, holdout 配额)
STRATA = {
    "single_table": (6, 3),
    "multi_join": (6, 3),
    "aggregation": (6, 3),
    "sorting": (4, 4),
    "time_filter": (4, 4),
    "nested_subquery": (4, 3),
}

# 已知失败题 / 口径修订题，必须进入 dev，保证 B1 修复能被直接回归
FORCED_DEV = ("Q030", "Q032", "Q048")

RISK_NOTES = [
    "sorting 共 8 题，划分后 dev 4 题 / holdout 4 题，两侧各占一半。",
    "dev30 内 sorting 单题权重 25pp（每错一题 EA 变化 1/4），结论必须结合题数证据，不可只看 EA 百分比。",
    "全集 50 题内 sorting 单题权重 12.5pp；dev30 的 sorting 结论不可直接外推到全集。",
    "holdout20 本轮零运行：A2/B1/B2 期间 holdout 运行次数 MUST 为 0，唯一一次运行留到 B 最终验收。",
    "Q030 / Q032 / Q048 为 A2 已确认的失败题，已强制放入 dev；holdout 内不含这三题。",
    "划分按 category 分层但题内难度仍有差异，holdout20 与 dev30 的 EA 不可直接相减解释为优化收益。",
]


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


def build_split(records: list[dict], seed: int) -> tuple[list[str], list[str]]:
    by_cat: dict[str, list[str]] = {cat: [] for cat in STRATA}
    for r in records:
        cat = r.get("category")
        if cat not in by_cat:
            raise SystemExit(f"[FAIL] {r.get('id')} 的 category={cat!r} 不在分层定义中")
        by_cat[cat].append(r["id"])

    rng = random.Random(seed)
    dev: list[str] = []
    holdout: list[str] = []

    for cat, (dev_n, holdout_n) in STRATA.items():
        ids = sorted(by_cat[cat])
        if len(ids) != dev_n + holdout_n:
            raise SystemExit(
                f"[FAIL] category={cat} 实际 {len(ids)} 题，与配额 {dev_n}+{holdout_n} 不一致"
            )

        forced = [i for i in FORCED_DEV if i in ids]
        if len(forced) > dev_n:
            raise SystemExit(f"[FAIL] category={cat} 的强制 dev 题数超过 dev 配额")
        pool = [i for i in ids if i not in forced]
        rng.shuffle(pool)
        take = dev_n - len(forced)
        cat_dev = forced + pool[:take]
        cat_holdout = pool[take:]
        if len(cat_holdout) != holdout_n:
            raise SystemExit(f"[FAIL] category={cat} holdout 数量异常: {len(cat_holdout)}")
        dev.extend(cat_dev)
        holdout.extend(cat_holdout)

    missing = [i for i in FORCED_DEV if i not in dev]
    if missing:
        raise SystemExit(f"[FAIL] 强制 dev 题未全部进入 dev: {missing}")

    return sorted(dev), sorted(holdout)


def count_by_category(ids: list[str], cat_of: dict[str, str]) -> dict[str, int]:
    counts = {cat: 0 for cat in STRATA}
    for i in ids:
        counts[cat_of[i]] += 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 dev30/holdout20 分层划分")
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
    cat_of = {r["id"]: r["category"] for r in records}
    if len(cat_of) != len(records):
        raise SystemExit("[FAIL] 数据集存在重复题号")

    dev, holdout = build_split(records, args.seed)
    if len(dev) != 30 or len(holdout) != 20:
        raise SystemExit(f"[FAIL] 划分数量异常: dev={len(dev)} holdout={len(holdout)}")

    payload = {
        "dataset_path": str(dataset_path),
        "dataset_sha256": sha256_file(dataset_path),
        "seed": args.seed,
        "strategy": "stratified_by_category_with_fixed_seed; forced_dev=Q030,Q032,Q048",
        "dev": dev,
        "holdout": holdout,
        "counts": {
            "dev": count_by_category(dev, cat_of),
            "holdout": count_by_category(holdout, cat_of),
        },
        "risk_notes": RISK_NOTES,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    split_hash = sha256_file(output_path)
    sha_path = output_path.with_suffix(".sha256")
    sha_path.write_text(f"{split_hash}  {output_path.name}\n", encoding="utf-8", newline="\n")

    print(f"数据集: {dataset_path}")
    print(f"数据集 sha256: {payload['dataset_sha256']}")
    print(f"seed: {args.seed}")
    print(f"dev({len(dev)}): {' '.join(dev)}")
    print(f"holdout({len(holdout)}): {' '.join(holdout)}")
    print("counts:")
    for split in ("dev", "holdout"):
        cells = " ".join(f"{cat}={payload['counts'][split][cat]}" for cat in STRATA)
        print(f"  {split:<8} {cells}")
    print(f"输出: {output_path}")
    print(f"划分文件 sha256: {split_hash}")
    print(f"sha256 记录: {sha_path}")
    print("[PASS] dev30/holdout20 划分完成（holdout 本轮未运行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
