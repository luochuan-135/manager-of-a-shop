"""T24: C5 v2 新未见 holdout 冻结完整性与旧资产只读保护测试（离线）。"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.stats_util import min_denominator_for_wilson_width  # noqa: E402
from eval.version_meta import sha256_file  # noqa: E402


def _sha256_lf(path: Path) -> str:
    """跨平台统一按 LF 规范化字节计算（Windows 生成的报告为 CRLF，git blob/Linux 为 LF）。"""
    import hashlib
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()

V2_DATASET = ROOT / "eval" / "dataset" / "nl2sql_C5v2.jsonl"
V2_SPLIT = ROOT / "eval" / "split_C5v2_holdout.json"
V2_SPLIT_SHA = ROOT / "eval" / "split_C5v2_holdout.sha256"
V2_LOCK = ROOT / "eval" / "C5_V2_VERSION_LOCK.json"
V2_CONTAM = ROOT / "eval" / "reports" / "c5v2_holdout_contamination.json"
OLD_LOCK = ROOT / "eval" / "C5_VERSION_LOCK.json"
OLD_DATASET = ROOT / "eval" / "dataset" / "nl2sql_C5.jsonl"
OLD_SPLIT = ROOT / "eval" / "split_C5_dev_holdout.json"


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_v2_holdout_assets_and_hashes_match_lock():
    split = json.loads(V2_SPLIT.read_text(encoding="utf-8"))
    lock = json.loads(V2_LOCK.read_text(encoding="utf-8"))
    records = _load_jsonl(V2_DATASET)

    assert sha256_file(V2_DATASET) == split["dataset_sha256"] == lock["dataset"]["sha256"]
    assert sha256_file(V2_SPLIT) == lock["split"]["sha256"]
    assert V2_SPLIT_SHA.read_text(encoding="utf-8").split()[0] == lock["split"]["sha256"]
    assert len(records) == lock["dataset"]["count"] == 152
    assert split["holdout"] == [r["id"] for r in records]
    assert split["dev"] == []
    assert sha256_file(ROOT / "eval" / "C5_HOLDOUT_PROTOCOL.md") == lock["protocol"]["sha256"]
    assert "## 9. T24" in (ROOT / "eval" / "C5_HOLDOUT_PROTOCOL.md").read_text(encoding="utf-8")


def test_v2_holdout_design_denominator_and_counts():
    records = _load_jsonl(V2_DATASET)
    lock = json.loads(V2_LOCK.read_text(encoding="utf-8"))
    ea_units = 0
    turn_behavior = Counter()
    for record in records:
        if record.get("turns"):
            for turn in record["turns"]:
                turn_behavior[turn["expected_behavior"]] += 1
                if turn["expected_behavior"] == "answer" and turn.get("gold_sql"):
                    ea_units += 1
        else:
            turn_behavior[record["expected_behavior"]] += 1
            if record["expected_behavior"] in ("answer", "default", "regression") and record.get("gold_sql"):
                ea_units += 1
    assert ea_units == lock["dataset"]["ea_denominator"] == 108
    assert ea_units >= min_denominator_for_wilson_width(0.20, p=0.5) == 93
    assert lock["sample_size"]["target_wilson_width_pp"] == 20.0
    assert lock["sample_size"]["min_ea_denominator"] == 93
    assert lock["run"]["status"] == "consumed"
    assert lock["run"]["allowed_runs"] == 1
    assert lock["run"]["runs_total"] == 1
    report_json = ROOT / lock["run"]["report_json"]["path"]
    report_md = ROOT / lock["run"]["report_md"]["path"]
    assert _sha256_lf(report_json) == lock["run"]["report_json"]["sha256"]
    assert _sha256_lf(report_md) == lock["run"]["report_md"]["sha256"]
    assert lock["old_holdout"]["status"] == "consumed_legacy"
    assert Counter(r["case_type"] for r in records) == {
        "answer": 84, "default": 16, "clarify": 18, "no_data": 18, "non_sql": 16,
    }
    assert sum(1 for r in records if r.get("turns")) == 12
    assert turn_behavior == {
        "answer": 96, "default": 16, "clarify": 18, "no_data": 18, "non_sql": 16,
    }


def test_v2_holdout_disjoint_from_old_assets_and_contamination_clean():
    old_records = _load_jsonl(OLD_DATASET)
    new_records = _load_jsonl(V2_DATASET)
    old_ids = {r["id"] for r in old_records}
    new_ids = [r["id"] for r in new_records]
    assert len(new_ids) == len(set(new_ids))
    assert not (set(new_ids) & old_ids)
    assert len({r["question"] for r in new_records}) == len(new_records)

    old_lock = json.loads(OLD_LOCK.read_text(encoding="utf-8"))
    assert sha256_file(OLD_DATASET) == old_lock["dataset"]["sha256"]
    assert sha256_file(OLD_SPLIT) == old_lock["split"]["sha256"]
    assert old_lock["c5_holdout_status"] == "consumed_legacy"

    report = json.loads(V2_CONTAM.read_text(encoding="utf-8"))
    assert report["total_hits"] == 0
    assert report["candidate_count"] == len(new_records)
    groups = {item["group"] for item in report["datasets"]}
    assert {"c5_dev", "c5_holdout", "mt_dev", "conflict_dev"} <= groups
    assert all(item["hits"] == 0 for item in report["datasets"])
