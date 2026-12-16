"""L15/L12: Pydantic 数据契约、增量 diff 与候选池隔离测试（离线）。"""

from __future__ import annotations

import copy
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.crawlers.contamination_check import (  # noqa: E402
    DEFAULT_HAMMING_THRESHOLD,
    DEFAULT_JACCARD_THRESHOLD,
    run_contamination_check,
)
from eval.crawlers.evidence_contract import (  # noqa: E402
    validate_contract,
)
from eval.crawlers.validate_evidence import (  # noqa: E402
    frozen_artifact_hashes,
    run_validation,
)

EVIDENCE_DIR = ROOT / "eval" / "crawlers" / "evidence" / "region_reference"
DATA_FILE = EVIDENCE_DIR / "region_reference.jsonl"
MANIFEST_FILE = EVIDENCE_DIR / "manifest.json"


def _records() -> list[dict]:
    return [json.loads(line) for line in DATA_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]


def _manifest() -> dict:
    return json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))


def test_current_evidence_passes_contract_gate():
    result = validate_contract([
        json.loads(line) for line in DATA_FILE.read_text(encoding="utf-8").splitlines() if line.strip()
    ], source_commit=_manifest()["commit_sha"], manifest=_manifest())
    assert result["ok"] is True
    assert result["errors"] == []
    metrics = result["metrics"]
    assert metrics["record_count"] == 367
    assert metrics["by_level"] == {"province": 34, "city": 333}
    assert metrics["duplicate_key_count"] == 0
    assert metrics["orphan_parent_count"] == 0
    assert metrics["unknown_parent_codes"] == []
    assert metrics["field_coverage"]["canonical_name"] == 1.0
    assert metrics["field_coverage"]["code"] >= 0.99
    assert metrics["field_coverage"]["aliases"] >= 0.85
    assert "single_source_repo" in result["warnings"]


def test_contract_rejects_schema_coverage_duplicate_orphan_and_freshness_violations():
    records = _records()
    manifest = _manifest()

    missing_name = copy.deepcopy(records)
    missing_name[0].pop("canonical_name")
    res = validate_contract(missing_name, source_commit=manifest["commit_sha"], manifest=manifest)
    assert res["ok"] is False
    assert any(e["code"] == "schema_error" and e["field"] == "canonical_name" for e in res["errors"])

    bad_url = copy.deepcopy(records)
    bad_url[0]["source_url"] = "http://insecure.example/x"
    res = validate_contract(bad_url, source_commit=manifest["commit_sha"], manifest=manifest)
    assert res["ok"] is False and any(e["code"] == "schema_error" for e in res["errors"])

    duplicate = copy.deepcopy(records)
    duplicate.append(copy.deepcopy(duplicate[0]))
    res = validate_contract(duplicate, source_commit=manifest["commit_sha"], manifest=manifest)
    assert res["ok"] is False and any(e["code"] == "duplicate_keys" for e in res["errors"])

    orphan = copy.deepcopy(records)
    city = next(r for r in orphan if r["level"] == "city")
    city["parent_code"] = "99"
    res = validate_contract(orphan, source_commit=manifest["commit_sha"], manifest=manifest)
    assert res["ok"] is False
    assert any(e["code"] == "orphan_parent" for e in res["errors"])
    assert any(e["code"] == "unknown_parent_codes" for e in res["errors"])

    unpinned = copy.deepcopy(records)
    unpinned[0]["source_url"] = "https://github.com/x/y/blob/master/a.json"
    res = validate_contract(unpinned, source_commit=manifest["commit_sha"], manifest=manifest)
    assert res["ok"] is False
    assert any(e["code"] == "source_url_not_commit_pinned" for e in res["errors"])

    fetched = datetime.fromisoformat(records[0]["fetched_at"])
    res = validate_contract(records, source_commit=manifest["commit_sha"], manifest=manifest,
                            now=fetched + timedelta(days=45))
    assert res["ok"] is False and any(e["code"] == "freshness" for e in res["errors"])


def test_validation_writes_baseline_diff_detects_changes_and_keeps_frozen_hashes(tmp_path):
    copied = tmp_path / "evidence"
    shutil.copytree(EVIDENCE_DIR, copied)
    for name in ("baseline_snapshot.json", "contract_report.json", "contamination_report.json", "quarantine.jsonl"):
        path = copied / name
        if path.exists():
            path.unlink()
    before_frozen = frozen_artifact_hashes()

    report = run_validation(copied, write_baseline=True)
    assert report["ok"] is True
    assert report["contamination"]["total_hits"] == 0
    assert report["manifest_errors"] == []
    assert report["baseline_diff"]["previous_present"] is False
    assert report["isolation"]["candidate_only"] is True
    assert report["isolation"]["frozen_artifacts_modified_by_validation"] is False
    assert frozen_artifact_hashes() == before_frozen
    assert (copied / "baseline_snapshot.json").exists()
    assert (copied / "contract_report.json").exists()
    assert (copied / "quarantine.jsonl").exists()

    # 第二次运行相对基线无变化
    report2 = run_validation(copied)
    assert report2["ok"] is True
    assert report2["baseline_diff"]["previous_present"] is True
    assert report2["baseline_diff"]["added_count"] == 0
    assert report2["baseline_diff"]["removed_count"] == 0
    assert report2["baseline_diff"]["changed_count"] == 0

    # 修改一条记录的 aliases 与新增一条，验证 diff 能捕获变化
    records = [
        json.loads(line) for line in (copied / "region_reference.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    records[0]["aliases"] = ["改名别名"]
    extra = copy.deepcopy(records[1])
    extra["canonical_name"] = "新增测试市"
    extra["code"] = "9999"
    extra["parent_code"] = next(r["code"] for r in records if r["level"] == "province")
    records.append(extra)
    new_bytes = ("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n").encode("utf-8")
    import hashlib
    (copied / "region_reference.jsonl").write_bytes(new_bytes)
    manifest = json.loads((copied / "manifest.json").read_text(encoding="utf-8"))
    manifest["output"]["record_count"] = len(records)
    manifest["output"]["sha256"] = hashlib.sha256(new_bytes).hexdigest()
    (copied / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    report3 = run_validation(copied)
    assert report3["ok"] is True
    assert report3["baseline_diff"]["added_count"] == 1
    assert report3["baseline_diff"]["changed_count"] == 1
    changed_key = report3["baseline_diff"]["changed"][0]["key"]
    assert "aliases" in report3["baseline_diff"]["changed"][0]["fields"]
    assert "city:9999" in report3["baseline_diff"]["added"]
    assert changed_key.startswith(("city:", "province:"))
