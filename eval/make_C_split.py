"""生成 C 阶段 dev80 / holdout40 分层划分。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/make_C_split.py
    .venv/Scripts/python.exe eval/make_C_split.py --seed 20261028

规则：
1. dev80 = 原 50 题（Q001–Q050）+ 30 道新题（模糊 8 / 歧义列名 7 / 无值 7 / 多轮 8）。
2. holdout40 = 40 道新题（每类 10），全部 C 开头，不含任何 Q 题号。
3. holdout 覆盖六类 SQL 题型与四类新题；行为配额：
   - 模糊：default 5 + clarify 5；
   - 歧义列名：correct_column 5 + clarify 5；
   - 无值：no_data 10；
   - 多轮：Turn1 clarify 3 题，其余 Turn1 answer。
4. 固定 seed，结果可复现；输出 split JSON 及其 sha256。
5. 本脚本只划分，不运行评测；C holdout 在 C4 前零运行。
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

DEFAULT_DATASET = HERE / "dataset" / "nl2sql_C_120.jsonl"
DEFAULT_OUTPUT = HERE / "split_C_dev80_holdout40.json"
DEFAULT_SEED = 20261028

SPLIT_NAME = "C_dev80_holdout40"
SQL_CATEGORIES = (
    "single_table", "multi_join", "aggregation", "sorting", "time_filter", "nested_subquery",
)
NEW_CASE_TYPES = ("vague", "ambiguous_column", "no_value", "multi_turn")
ORIGINAL_IDS = {f"Q{i:03d}" for i in range(1, 51)}

HOLDOUT_TOTAL = {"vague": 10, "ambiguous_column": 10, "no_value": 10, "multi_turn": 10}
HOLDOUT_BEHAVIOR = {
    "vague": {"default": 5, "clarify": 5},
    "ambiguous_column": {"correct_column": 6, "clarify": 4},
    "no_value": {"no_data": 10},
}
MULTI_TURN1_CLARIFY = 2
# 新题 sorting 仅 5 题且单题权重高：全部放入 holdout（dev80 的 sorting 由原 50 题中的 8 题承担）
FORCE_HOLDOUT_CATEGORIES = ("sorting",)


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


def turn1_behavior(record: dict) -> str:
    turns = record.get("turns") or []
    return turns[0].get("expected_behavior") if turns else ""


def build_split(records: list[dict], seed: int) -> tuple[list[str], list[str]]:
    if len(records) != 120:
        raise SystemExit(f"[FAIL] 数据集应为 120 条，实际 {len(records)}")
    by_id = {r["id"]: r for r in records}
    if len(by_id) != len(records):
        raise SystemExit("[FAIL] 数据集存在重复题号")

    new_ids = {i for i in by_id if i.startswith("C")}
    if not new_ids:
        raise SystemExit("[FAIL] 数据集中没有 C 开头的新题")

    rng = random.Random(seed)
    selected: set[str] = set()

    # 4.0 高权重题型强制进入 holdout（sorting 新题仅 5 题，单题权重高）
    for category in FORCE_HOLDOUT_CATEGORIES:
        selected.update(
            rid for rid in sorted(new_ids) if by_id[rid]["category"] == category
        )

    # 4.1 六类 SQL 题型锚点：优先歧义列名题（correct_column，避免占用多轮 Turn1 clarify 配额）
    for category in SQL_CATEGORIES:
        if category in FORCE_HOLDOUT_CATEGORIES:
            continue
        picked = None
        for case_type in ("ambiguous_column", "vague", "multi_turn"):
            candidates = [
                rid for rid in sorted(new_ids)
                if by_id[rid]["case_type"] == case_type
                and by_id[rid]["category"] == category
                and rid not in selected
            ]
            if candidates:
                picked = candidates[0]
                break
        if not picked:
            raise SystemExit(f"[FAIL] 新题中找不到 category={category} 的 holdout 锚点")
        selected.add(picked)

    # 4.2 模糊题：default / clarify 各 5
    vague_pool = {
        "default": [i for i in sorted(new_ids) if by_id[i]["case_type"] == "vague" and by_id[i]["expected_behavior"] == "default" and i not in selected],
        "clarify": [i for i in sorted(new_ids) if by_id[i]["case_type"] == "vague" and by_id[i]["expected_behavior"] == "clarify" and i not in selected],
    }
    for behavior, quota in HOLDOUT_BEHAVIOR["vague"].items():
        already = sum(
            1 for i in selected
            if by_id[i]["case_type"] == "vague" and by_id[i]["expected_behavior"] == behavior
        )
        need = quota - already
        pool = vague_pool[behavior]
        rng.shuffle(pool)
        if need < 0 or len(pool) < need:
            raise SystemExit(f"[FAIL] vague/{behavior} 候选不足：已有 {already}，缺口 {need}，候选 {len(pool)}")
        selected.update(pool[:need])

    # 4.3 歧义列名：correct_column 6 / clarify 4
    amb_pool = {
        "correct_column": [i for i in sorted(new_ids) if by_id[i]["case_type"] == "ambiguous_column" and by_id[i]["expected_behavior"] == "correct_column" and i not in selected],
        "clarify": [i for i in sorted(new_ids) if by_id[i]["case_type"] == "ambiguous_column" and by_id[i]["expected_behavior"] == "clarify" and i not in selected],
    }
    for behavior, quota in HOLDOUT_BEHAVIOR["ambiguous_column"].items():
        already = sum(
            1 for i in selected
            if by_id[i]["case_type"] == "ambiguous_column" and by_id[i]["expected_behavior"] == behavior
        )
        need = quota - already
        pool = amb_pool[behavior]
        rng.shuffle(pool)
        if need < 0 or len(pool) < need:
            raise SystemExit(f"[FAIL] ambiguous_column/{behavior} 候选不足：已有 {already}，缺口 {need}，候选 {len(pool)}")
        selected.update(pool[:need])

    # 4.4 无值题：10 题
    nv_pool = [i for i in sorted(new_ids) if by_id[i]["case_type"] == "no_value" and i not in selected]
    rng.shuffle(nv_pool)
    quota = HOLDOUT_BEHAVIOR["no_value"]["no_data"]
    if len(nv_pool) < quota:
        raise SystemExit(f"[FAIL] no_value 候选不足：{len(nv_pool)} < {quota}")
    selected.update(nv_pool[:quota])

    # 4.5 多轮题：补足到 10 题，其中 Turn1 clarify 3 题
    multi_selected = [i for i in selected if by_id[i]["case_type"] == "multi_turn"]
    need = HOLDOUT_TOTAL["multi_turn"] - len(multi_selected)
    need_clarify = MULTI_TURN1_CLARIFY - sum(1 for i in multi_selected if turn1_behavior(by_id[i]) == "clarify")
    if need_clarify < 0:
        raise SystemExit("[FAIL] 多轮锚点已超过 Turn1 clarify 配额；请调整锚点策略")

    clarify_pool = [i for i in sorted(new_ids) if by_id[i]["case_type"] == "multi_turn" and turn1_behavior(by_id[i]) == "clarify" and i not in selected]
    answer_pool = [i for i in sorted(new_ids) if by_id[i]["case_type"] == "multi_turn" and turn1_behavior(by_id[i]) == "answer" and i not in selected]
    rng.shuffle(clarify_pool)
    rng.shuffle(answer_pool)
    if len(clarify_pool) < need_clarify:
        raise SystemExit(f"[FAIL] 多轮 Turn1 clarify 候选不足：{len(clarify_pool)} < {need_clarify}")
    selected.update(clarify_pool[:need_clarify])
    remaining = need - need_clarify
    if len(answer_pool) < remaining:
        raise SystemExit(f"[FAIL] 多轮 Turn1 answer 候选不足：{len(answer_pool)} < {remaining}")
    selected.update(answer_pool[:remaining])

    # 4.6 断言配额与覆盖
    for case_type, total in HOLDOUT_TOTAL.items():
        actual = sum(1 for i in selected if by_id[i]["case_type"] == case_type)
        if actual != total:
            raise SystemExit(f"[FAIL] holdout case_type={case_type} 应为 {total}，实际 {actual}")

    holdout_categories = {by_id[i]["category"] for i in selected}
    missing = [c for c in SQL_CATEGORIES if c not in holdout_categories]
    if missing:
        raise SystemExit(f"[FAIL] holdout 缺少 SQL 题型覆盖: {missing}")

    holdout = sorted(selected)
    dev_new = sorted(new_ids - selected)
    if len(holdout) != 40 or len(dev_new) != 30:
        raise SystemExit(f"[FAIL] holdout={len(holdout)} dev_new={len(dev_new)} 数量异常")

    dev = sorted(ORIGINAL_IDS) + dev_new
    return dev, holdout


def counts(ids: list[str], by_id: dict[str, dict]) -> dict:
    case_type = Counter(by_id[i]["case_type"] for i in ids)
    behavior = Counter(by_id[i]["expected_behavior"] for i in ids)
    category = Counter(by_id[i]["category"] for i in ids)
    turn1 = Counter(
        turn1_behavior(by_id[i]) for i in ids if by_id[i]["case_type"] == "multi_turn"
    )
    return {
        "total": len(ids),
        "case_type": {k: case_type.get(k, 0) for k in ("standard",) + NEW_CASE_TYPES},
        "behavior": {k: behavior.get(k, 0) for k in ("answer", "clarify", "default", "correct_column", "no_data")},
        "category": {k: category.get(k, 0) for k in SQL_CATEGORIES},
        "multi_turn_turn1_behavior": dict(turn1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 C dev80 / holdout40 划分")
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

    dev, holdout = build_split(records, args.seed)
    dev_counts = counts(dev, by_id)
    holdout_counts = counts(holdout, by_id)

    sorting_count = holdout_counts["category"].get("sorting", 0)
    risk_notes = [
        "C holdout40 单题权重 2.5pp（每错一题严格 EA 变化 1/40=2.5pp）。",
        (
            f"holdout40 内 sorting {sorting_count} 题，单题权重约 {round(100 / sorting_count, 1)}pp；"
            "若 sorting 为 6 题则单题约 16.7pp，结论必须结合题数与题型证据，不可只看 EA 百分比。"
        ),
        "holdout40 全部为 C 开头新题，不含 Q001–Q050；原 50 题全部进入 dev80。",
        "四类新题在 holdout 各 10 题；六类 SQL 题型均至少 1 题（含多轮最终轮题型）。",
        "sorting 新题仅 5 题，全部放入 holdout（dev80 的 sorting 由原 50 题中的 8 题承担），单题权重 20pp。",
        "行为层配额：模糊 default 5 + clarify 5；歧义列名 correct_column 6 + clarify 4；无值 no_data 10；多轮 Turn1 clarify 2 题。",
        "C holdout 本轮零运行：C2/C3 只用 dev80，唯一一次验收留到 C4。",
        "划分固定 seed，但题内难度仍有差异；dev80 与 holdout40 的 EA 不可直接相减解释为优化收益。",
    ]

    payload = {
        "split_name": SPLIT_NAME,
        "dataset_path": str(dataset_path),
        "dataset": "eval/dataset/nl2sql_C_120.jsonl",
        "dataset_sha256": sha256_file(dataset_path),
        "seed": args.seed,
        "strategy": (
            "stratified_by_case_type_with_behavior_quotas; "
            "forced_holdout_categories=sorting; "
            "sql_category_anchors=multi_turn>ambiguous_column>vague; "
            "dev80=original50+new30; holdout40=new40(C only)"
        ),
        "dev": dev,
        "dev_original": sorted(ORIGINAL_IDS),
        "dev_new": [i for i in dev if i.startswith("C")],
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
            "holdout_all_c_prefixed": all(i.startswith("C") for i in holdout),
            "holdout_contains_q_ids": sorted(i for i in holdout if i.startswith("Q")),
        },
        "risk_notes": risk_notes,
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
    print(f"split: {SPLIT_NAME}")
    print(f"dev({len(dev)}): 原 50 + 新 {len(payload['dev_new'])}")
    print(f"holdout({len(holdout)}): {' '.join(holdout)}")
    print("counts:")
    for split in ("dev", "holdout"):
        cells = " ".join(f"{k}={v}" for k, v in payload["counts"][split]["case_type"].items())
        print(f"  {split:<8} {cells}")
    print(f"holdout 六类覆盖: {' '.join(payload['coverage']['holdout_sql_categories'])}")
    print(f"输出: {output_path}")
    print(f"划分文件 sha256: {split_hash}")
    print(f"sha256 记录: {sha_path}")
    print("[PASS] C dev80 / holdout40 划分完成（holdout 本轮未运行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
