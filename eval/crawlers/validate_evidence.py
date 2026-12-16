"""证据型数据门禁入口（L14/L15）：污染检测 + 数据契约 + 基线 diff + 候选池隔离证明。

用法（项目根目录）：
    .venv\\Scripts\\python.exe eval\\crawlers\\validate_evidence.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from eval.crawlers.contamination_check import (  # noqa: E402
    DEFAULT_HAMMING_THRESHOLD,
    DEFAULT_JACCARD_THRESHOLD,
    run_contamination_check,
)
from eval.crawlers.evidence_contract import (  # noqa: E402
    ContractThresholds,
    diff_snapshots,
    snapshot_records,
    validate_contract,
)

DEFAULT_EVIDENCE_DIR = PROJECT_ROOT / "eval" / "crawlers" / "evidence" / "region_reference"
FROZEN_ARTIFACTS = (
    "eval/dataset/nl2sql_C5.jsonl",
    "eval/split_C5_dev_holdout.json",
    "eval/dataset/nl2sql_mt_dev.jsonl",
    "infra/docker/mysql/dw.sql",
)


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def frozen_artifact_hashes(root: Path = PROJECT_ROOT) -> dict[str, str]:
    hashes = {}
    for rel in FROZEN_ARTIFACTS:
        path = root / rel
        hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "MISSING"
    return hashes


def run_validation(evidence_dir: Path, *, baseline_path: Path | None = None,
                   datasets: list[Mapping[str, Any]] | None = None,
                   now: datetime | None = None,
                   thresholds: ContractThresholds | None = None,
                   hamming_threshold: int = DEFAULT_HAMMING_THRESHOLD,
                   jaccard_threshold: float = DEFAULT_JACCARD_THRESHOLD,
                   write_baseline: bool = False) -> dict[str, Any]:
    evidence_dir = Path(evidence_dir)
    data_file = evidence_dir / "region_reference.jsonl"
    manifest_file = evidence_dir / "manifest.json"
    records = _load_jsonl(data_file)
    manifest = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.exists() else None
    frozen_before = frozen_artifact_hashes()

    contamination = run_contamination_check(
        data_file, evidence_dir, datasets=datasets,
        hamming_threshold=hamming_threshold, jaccard_threshold=jaccard_threshold)
    source_commit = None
    if manifest:
        source_commit = str(manifest.get("commit_sha") or (manifest.get("source") or {}).get("commit_sha") or "")
    contract = validate_contract(records, source_commit=source_commit or None,
                                 manifest=manifest, now=now, thresholds=thresholds)

    # manifest 与规范化输出 sha/记录数一致性
    manifest_errors: list[dict[str, Any]] = []
    if manifest is None:
        manifest_errors.append({"code": "manifest_missing", "message": "manifest.json 不存在"})
    else:
        expected_sha = str((manifest.get("output") or {}).get("sha256") or "")
        actual_sha = hashlib.sha256(data_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        if expected_sha != actual_sha:
            manifest_errors.append({"code": "manifest_output_sha_mismatch", "expected": expected_sha,
                                    "actual": actual_sha})
        expected_count = (manifest.get("output") or {}).get("record_count")
        if expected_count is not None and int(expected_count) != len(records):
            manifest_errors.append({"code": "manifest_output_count_mismatch", "expected": expected_count,
                                    "actual": len(records)})
        if not manifest.get("parser_version"):
            manifest_errors.append({"code": "manifest_parser_version_missing"})

    baseline_path = Path(baseline_path) if baseline_path else (evidence_dir / "baseline_snapshot.json")
    previous = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else None
    current_snapshot = snapshot_records(records)
    baseline_diff = diff_snapshots(previous, current_snapshot)
    if write_baseline or not baseline_path.exists():
        baseline_path.write_text(json.dumps(current_snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

    frozen_after = frozen_artifact_hashes()
    frozen_unchanged = frozen_before == frozen_after
    isolation = {
        "candidate_only": True,
        "policy": "candidate data must pass contamination+contract gates and never be written into gold/frozen datasets or DW",
        "frozen_artifacts": frozen_after,
        "frozen_artifacts_modified_by_validation": not frozen_unchanged,
    }
    if not frozen_unchanged:
        manifest_errors.append({"code": "frozen_artifacts_modified", "message": "冻结评测数据或 DW SQL 被修改"})

    ok = (contract["ok"] and contamination["total_hits"] == 0
          and len(manifest_errors) == 0)
    report = {
        "ok": ok,
        "evidence_dir": str(evidence_dir),
        "manifest_errors": manifest_errors,
        "contamination": {k: v for k, v in contamination.items()
                          if k not in ("clean_records", "quarantine_records")},
        "contract": contract,
        "baseline_diff": baseline_diff,
        "isolation": isolation,
    }
    report_path = evidence_dir / "contract_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_file"] = str(report_path)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="证据型爬虫数据门禁：污染检测 + Pydantic 契约 + diff")
    parser.add_argument("--evidence-dir", default=str(DEFAULT_EVIDENCE_DIR))
    parser.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--hamming", type=int, default=DEFAULT_HAMMING_THRESHOLD)
    parser.add_argument("--jaccard", type=float, default=DEFAULT_JACCARD_THRESHOLD)
    args = parser.parse_args(argv)
    report = run_validation(
        Path(args.evidence_dir), write_baseline=args.write_baseline,
        hamming_threshold=args.hamming, jaccard_threshold=args.jaccard)
    contract = report["contract"]
    print(f"ok={report['ok']} contract_ok={contract['ok']} "
          f"contamination_hits={report['contamination']['total_hits']} "
          f"manifest_errors={len(report['manifest_errors'])}")
    print(f"records={contract['metrics']['record_count']} by_level={contract['metrics']['by_level']}")
    print(f"baseline_diff={json.dumps({k: v for k, v in report['baseline_diff'].items() if k != 'changed'}, ensure_ascii=False)}")
    print(f"report={report['report_file']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
