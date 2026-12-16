"""Stage 3: 行政区划参考数据爬虫产物静态质量校验（离线，不联网/不连 DB）。"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EVIDENCE_DIR = ROOT / "eval" / "crawlers" / "evidence" / "region_reference"
DATA_FILE = EVIDENCE_DIR / "region_reference.jsonl"
REPORT_FILE = EVIDENCE_DIR / "quality_report.json"


def _load():
    records = [json.loads(line) for line in DATA_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    report = json.loads(REPORT_FILE.read_text(encoding="utf-8"))
    return records, report


def test_region_reference_provenance_and_hashes():
    _, report = _load()
    source = report["source"]
    assert source["name"] == "modood/Administrative-divisions-of-China"
    assert source["license"] == "WTFPL"
    assert source["commit_sha"] and len(source["commit_sha"]) == 40
    assert source["compliance"]["public_data_only"] is True
    assert source["compliance"]["login_or_captcha_bypass"] is False
    assert report["exceptions"] == []
    assert len(source["files"]) == 3
    for src in source["files"]:
        decoded = EVIDENCE_DIR / src["decoded_file"]
        raw_api = EVIDENCE_DIR / src["raw_api_file"]
        assert decoded.exists() and raw_api.exists()
        assert src["size_matches_decoded"] is True
        assert hashlib.sha256(decoded.read_bytes()).hexdigest() == src["sha256"]
        assert src["api_url"].startswith("https://api.github.com/")
        assert src["html_url"].startswith("https://github.com/")
        assert source["commit_sha"] in src["html_url"]


def test_region_reference_records_quality_and_coverage():
    records, report = _load()
    quality = report["quality"]
    assert len(records) == quality["record_count"] == report["output"]["record_count"]
    assert len(records) >= 300
    levels = Counter(r["level"] for r in records)
    assert levels["province"] == 34
    assert levels["city"] >= 300
    assert quality["by_level"] == dict(levels)

    required = ["canonical_name", "short_name", "level", "province_name",
                "source_file", "source_url", "source_commit", "fetched_at", "license"]
    for field in required:
        assert all(r.get(field) not in (None, "") for r in records), field
    assert all(r["license"] == "WTFPL" for r in records)
    assert all(len(r["source_commit"]) == 40 for r in records)

    keys = [
        (r["level"], r["code"]) if r.get("code") else (r["level"], r["canonical_name"])
        for r in records
    ]
    assert len(keys) == len(set(keys))
    assert report["dedup"]["duplicates_removed"] == 0
    assert report["dedup"]["filtered_placeholder_cities"] >= 1

    province_codes = {r["code"] for r in records if r["level"] == "province" and r.get("code")}
    city_records = [r for r in records if r["level"] == "city"]
    assert all(r.get("province_name") for r in city_records)
    assert all(r.get("parent_code") in province_codes for r in city_records)
    assert quality["orphan_parent_count"] == 0
    assert quality["unknown_parent_codes"] == []

    assert len(quality["spot_checks"]) == 5
    assert quality["spot_checks_all_match"] is True
    assert quality["raw_source_size_matches"] is True

    dw = quality["existing_dim_region"]
    assert dw["available"] is True
    assert dw["reference_provinces"] == 34
    assert dw["matched_count"] >= 1
    assert dw["missing_existing_not_in_reference"] == []
    assert dw["matched_count"] + dw["new_from_reference_count"] == 34
    assert dw["coverage_after_reference"] == "34/34"
    assert report["output"]["sha256"] == hashlib.sha256(DATA_FILE.read_bytes()).hexdigest()
