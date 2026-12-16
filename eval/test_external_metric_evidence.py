"""L16: T11 外部指标口径证据、冲突清单与复核记录离线校验。"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.crawlers.fetch_external_metric_evidence import (  # noqa: E402
    build_evidence,
    load_internal_metrics,
)

EVIDENCE_DIR = ROOT / "eval" / "crawlers" / "evidence" / "external_metric_evidence"
INTERNAL_CONFIG = ROOT / "conf" / "meta_config.yaml"


def _load():
    manifest = json.loads((EVIDENCE_DIR / "manifest.json").read_text(encoding="utf-8"))
    evidence = json.loads((EVIDENCE_DIR / "external_metric_evidence.json").read_text(encoding="utf-8"))
    conflicts = json.loads((EVIDENCE_DIR / "conflicts.json").read_text(encoding="utf-8"))
    return manifest, evidence, conflicts


def test_external_evidence_provenance_and_raw_consistency():
    manifest, evidence, conflicts = _load()
    assert manifest["source"]["license"] == "MIT"
    assert evidence["external_source"]["license"] == "MIT"
    assert len(manifest["commit_sha"]) == 40
    assert manifest["source"]["repo_url"] == "https://github.com/brunolnetto/deh-dbt-mastery"
    assert manifest["parser_version"] == evidence["parser_version"]
    assert manifest["compliance"]["public_data_only"] is True
    assert manifest["compliance"]["login_or_captcha_bypass"] is False
    assert manifest["files"] and len(manifest["files"]) == 2
    raw_texts = {}
    for entry in manifest["files"]:
        raw_path = EVIDENCE_DIR / entry["decoded_file"]
        assert raw_path.exists()
        assert hashlib.sha256(raw_path.read_bytes()).hexdigest() == entry["decoded_sha256"]
        assert manifest["commit_sha"] in entry["html_url"]
        assert entry["html_url"].startswith("https://github.com/brunolnetto/deh-dbt-mastery/blob/")
        assert entry["size_matches_decoded"] is True
        assert entry["key"] not in raw_texts
        raw_texts[entry["key"]] = raw_path.read_text(encoding="utf-8")
    assert evidence["external_source"]["exceptions"] == []

    # 抽查外部指标证据：URL 固定 commit、license、摘录与 raw yaml 原文一致
    external_items = [m for metric in evidence["metrics"] for m in metric["external_metrics"]]
    assert len(external_items) >= 5
    for item in external_items:
        assert item["license"] == "MIT"
        assert item["source_commit"] == manifest["commit_sha"]
        assert manifest["commit_sha"] in item["source_url"]
        raw_text = raw_texts["semantic_orders" if "semantic_orders" in item["source_file"] else "semantic_products"]
        assert item["name"] in raw_text
        assert item["description"] in raw_text

    # 冲突清单：真实口径冲突 + 范围差异，字段齐全
    assert conflicts["count"] == len(conflicts["conflicts"]) == 3
    first = next(c for c in conflicts["conflicts"] if c["id"] == "CONFLICT-001")
    assert first["internal_metric"] == "销售额"
    assert first["external_metric"] == "revenue"
    assert first["severity"] == "high" and first["owner"] and first["status"] == "open"
    assert "paid orders" in first["description"] or "已支付" in first["description"]


def test_external_evidence_covers_all_internal_metrics_and_records_pending_review():
    manifest, evidence, conflicts = _load()
    internal_cfg = yaml.safe_load(INTERNAL_CONFIG.read_text(encoding="utf-8"))
    internal_names = [m["name"] for m in internal_cfg["metrics"]]
    assert len(internal_names) == 12
    entries = {m["metric_name"]: m for m in evidence["metrics"]}
    assert set(entries) == set(internal_names)
    summary = evidence["summary"]
    assert summary["internal_metrics"] == 12
    assert summary["aligned"] == 5
    assert summary["conflict"] == 1
    assert summary["blocked"] == 6
    assert summary["unmatched_internal_metrics"] == []
    assert summary["human_review_status"] == "pending_human_review"
    assert summary["human_review_pending_count"] == 12
    assert summary["human_reviewed_count"] == 0

    aligned_names = {"GMV", "AOV", "订单笔数", "销量", "客户数"}
    assert {n for n, e in entries.items() if e["alignment_status"] == "aligned"} == aligned_names
    assert entries["销售额"]["alignment_status"] == "conflict"
    for name in aligned_names:
        assert entries[name]["external_metrics"]
        assert entries[name]["blocked_reason"] is None
    for name, entry in entries.items():
        if entry["alignment_status"] == "blocked":
            assert entry["blocked_reason"] and entry["external_metrics"] == []
        assert entry["internal"]["definition"]
        assert entry["human_review"]["status"] == "pending_human_review"
        assert entry["human_review"]["reviewer"] is None

    assert len(evidence["human_review_records"]) == 12
    assert all(r["human_review_status"] == "pending_human_review" for r in evidence["human_review_records"])
    assert evidence["human_review_summary"]["status"] == "pending_human_review"
    assert conflicts["human_review_summary"]["status"] == "pending_human_review"

    # 内部指标定义未被改写
    current_sha = hashlib.sha256(INTERNAL_CONFIG.read_bytes()).hexdigest()
    assert evidence["internal_source"]["sha256"] == current_sha


def test_external_evidence_can_be_rebuilt_offline_from_raw_snapshots():
    manifest, evidence, _conflicts = _load()
    files = manifest["files"]
    decoded = {}
    for entry in files:
        decoded[entry["key"]] = (EVIDENCE_DIR / entry["decoded_file"]).read_text(encoding="utf-8")
    internal_metrics, internal_sha = load_internal_metrics()
    rebuilt, rebuilt_conflicts, rebuilt_manifest = build_evidence(
        decoded=decoded, files=files, repo_info=manifest["source"]["repo"],
        commit_sha=manifest["commit_sha"], fetched_at=manifest["fetched_at"],
        internal_metrics=internal_metrics, internal_sha256=internal_sha, errors=[])
    assert rebuilt["summary"] == evidence["summary"]
    assert rebuilt["human_review_records"] == evidence["human_review_records"]
    assert rebuilt_conflicts["conflicts"] == _conflicts["conflicts"]
    assert rebuilt_manifest["commit_sha"] == manifest["commit_sha"]
    assert rebuilt_manifest["output"]["aligned"] == evidence["summary"]["aligned"]
