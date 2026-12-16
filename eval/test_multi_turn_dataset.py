"""T07: 多轮 dev 数据集静态校验（离线，不连 DB/LLM）。"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent.nodes.sql_output_guard import classify_sql_output  # noqa: E402

DATASET = ROOT / "eval" / "dataset" / "nl2sql_mt_dev.jsonl"
C5_SPLIT = ROOT / "eval" / "split_C5_dev_holdout.json"
FOLLOWUP_CATEGORIES = ("same_month", "change_dimension", "change_filter_value", "keep_caliber")


def _records() -> list[dict]:
    return [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_mt_dataset_count_and_category_coverage():
    records = _records()
    assert len(records) >= 15
    counts = Counter(r["followup_category"] for r in records)
    assert set(counts) == set(FOLLOWUP_CATEGORIES)
    for cat in FOLLOWUP_CATEGORIES:
        assert counts[cat] >= 4, f"{cat} 覆盖不足: {counts[cat]}"
    assert sum(len(r["turns"]) for r in records) >= 30


def test_mt_dataset_ids_isolated_from_c5_and_other_splits():
    records = _records()
    ids = [r["id"] for r in records]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("MT_") for i in ids)
    split = json.loads(C5_SPLIT.read_text(encoding="utf-8"))
    forbidden = set(split.get("dev") or []) | set(split.get("holdout") or [])
    assert not (set(ids) & forbidden)
    for other in ("eval/split_C_dev80_holdout40.json", "eval/split_dev30_holdout20.json"):
        path = ROOT / other
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            other_ids = set()
            for value in data.values():
                if isinstance(value, list):
                    other_ids |= set(value)
            assert not (set(ids) & other_ids)


def test_mt_dataset_schema_and_gold_sql():
    records = _records()
    for case in records:
        assert case["case_type"] == "multi_turn"
        assert case["followup_category"] in FOLLOWUP_CATEGORIES
        turns = case["turns"]
        assert len(turns) >= 2
        assert turns[0]["user"] != turns[1]["user"]
        for idx, turn in enumerate(turns, start=1):
            assert turn["expected_behavior"] in ("answer", "default", "clarify", "no_data", "non_sql")
            assert str(turn["user"]).strip()
            if turn["expected_behavior"] in ("answer", "default"):
                verdict = classify_sql_output(turn["gold_sql"])
                assert verdict["ok"], f"{case['id']}#{idx} gold_sql 未通过只读 SELECT 守卫: {verdict}"
                assert turn["gold_tables"]
                assert isinstance(turn.get("result_snapshot"), list) and turn["result_snapshot"]
                assert turn.get("result_row_count", 0) >= 1
