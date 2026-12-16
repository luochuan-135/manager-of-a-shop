"""L14: 污染/泄漏检测与 quarantine 脱敏测试（离线）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.crawlers.contamination_check import (  # noqa: E402
    candidate_document,
    check_contamination,
    run_contamination_check,
)

EVIDENCE_DIR = ROOT / "eval" / "crawlers" / "evidence" / "region_reference"
DATA_FILE = EVIDENCE_DIR / "region_reference.jsonl"


def _records() -> list[dict]:
    return [json.loads(line) for line in DATA_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_current_region_reference_has_zero_contamination():
    report = run_contamination_check(DATA_FILE, EVIDENCE_DIR)
    assert report["method"] == "simhash64+token_jaccard"
    assert report["candidate_count"] == len(_records()) == 367
    assert report["total_hits"] == 0
    assert report["clean_count"] == 367
    assert report["holdout_content_logged"] is False
    groups = {item["group"]: item for item in report["datasets"]}
    assert "c5_dev" in groups and "c5_holdout" in groups and "mt_dev" in groups
    assert all(item["hits"] == 0 for item in groups.values())
    quarantine = EVIDENCE_DIR / "quarantine.jsonl"
    assert quarantine.exists() and quarantine.read_text(encoding="utf-8") == ""


def test_synthetic_contamination_is_quarantined_without_leaking_holdout_text(tmp_path):
    candidate = {
        "canonical_name": "测试省", "short_name": "测试", "aliases": ["测试"], "code": "99",
        "level": "province", "parent_code": None, "province_name": "测试省",
        "source_file": "dist/provinces.json", "source_url": "https://example.invalid/x",
        "source_commit": "a" * 40, "fetched_at": "2026-12-16T10:00:00+08:00", "license": "WTFPL",
    }
    clean_candidate = {**candidate, "canonical_name": "干净省", "short_name": "干净",
                       "aliases": ["干净"], "code": "98", "province_name": "干净省"}
    candidate_path = tmp_path / "candidate.jsonl"
    candidate_path.write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in (candidate, clean_candidate)) + "\n",
        encoding="utf-8")
    secret_eval_text = candidate_document(candidate) + "机密"
    eval_path = tmp_path / "eval_holdout.jsonl"
    eval_path.write_text(
        json.dumps({"id": "H1", "question": secret_eval_text}, ensure_ascii=False) + "\n",
        encoding="utf-8")
    split_path = tmp_path / "split.json"
    split_path.write_text(json.dumps({"dev": [], "holdout": ["H1"]}), encoding="utf-8")

    out_dir = tmp_path / "out"
    report = run_contamination_check(
        candidate_path, out_dir,
        datasets=[{"name": "fixture", "path": eval_path, "split_file": split_path}])
    assert report["total_hits"] == 1
    assert report["clean_count"] == 1
    assert report["hits"][0]["matched_group"] == "fixture_holdout"
    assert "matched_ref_hash" in report["hits"][0]

    report_text = (out_dir / "contamination_report.json").read_text(encoding="utf-8")
    quarantine_text = (out_dir / "quarantine.jsonl").read_text(encoding="utf-8")
    assert "机密" not in report_text and "机密" not in quarantine_text
    assert "测试省" not in report_text  # 报告仅保留脱敏哈希/键
    quarantined = [json.loads(line) for line in quarantine_text.splitlines() if line.strip()]
    assert len(quarantined) == 1
    assert quarantined[0]["canonical_name"] == "测试省"
    assert quarantined[0]["_quarantine"]["matched_group"] == "fixture_holdout"


def test_check_contamination_pure_function_filters_hits():
    record = {
        "canonical_name": "甲市", "short_name": "甲", "aliases": [], "code": "1",
        "level": "city", "parent_code": "01", "province_name": "甲省",
    }
    eval_path = None  # 用内存数据集无法直接传 dict，改为临时文件见下
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "eval.jsonl"
        p.write_text(json.dumps({"id": "E1", "question": candidate_document(record)},
                                ensure_ascii=False) + "\n", encoding="utf-8")
        result = check_contamination([record, {**record, "canonical_name": "乙市", "code": "2"}],
                                     datasets=[{"name": "mem", "path": p}])
    assert result["total_hits"] == 1
    assert len(result["clean_records"]) == 1
    assert result["clean_records"][0]["canonical_name"] == "乙市"
    assert len(result["quarantine_records"]) == 1
    assert eval_path is None
