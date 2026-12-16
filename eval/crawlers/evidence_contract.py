"""L15 数据契约门禁：Pydantic v2 记录模型 + 覆盖率/唯一性/父子/来源/新鲜度/多样性检查 + 增量 diff。

纯函数、离线；不修改任何数据文件或冻结评测集。
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

REQUIRED_FIELDS = (
    "canonical_name", "short_name", "level", "province_name",
    "source_file", "source_url", "source_commit", "fetched_at", "license",
)
DIFF_FIELDS = (
    "canonical_name", "short_name", "aliases", "code", "level",
    "parent_code", "province_name", "source_file", "source_url",
    "source_commit", "fetched_at", "license",
)


class RegionRecordModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical_name: str = Field(min_length=1)
    short_name: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    code: str | None = None
    level: Literal["province", "city"]
    parent_code: str | None = None
    province_name: str = Field(min_length=1)
    source_file: str = Field(min_length=1)
    source_url: str = Field(min_length=1)
    source_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    fetched_at: str = Field(min_length=1)
    license: str = Field(min_length=1)

    @field_validator("source_url")
    @classmethod
    def _source_url_https(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError("source_url 必须是 https URL")
        return value

    @field_validator("fetched_at")
    @classmethod
    def _parse_fetched_at(cls, value: str) -> str:
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"fetched_at 不是合法 ISO 时间: {value}") from exc
        return value


@dataclass(frozen=True)
class ContractThresholds:
    min_records: int = 300
    required_coverage: float = 1.0
    min_code_coverage: float = 0.99
    min_alias_coverage: float = 0.85
    min_parent_code_coverage: float = 0.90
    max_age_days: int = 30
    max_future_skew_days: int = 1
    min_levels: int = 2
    min_source_files: int = 2


def record_key(record: Mapping[str, Any]) -> str:
    level = str(record.get("level") or "")
    ident = record.get("code") or record.get("canonical_name") or ""
    return f"{level}:{ident}"


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def validate_contract(records: list[dict], *, source_commit: str | None = None,
                      manifest: Mapping[str, Any] | None = None,
                      now: datetime | None = None,
                      thresholds: ContractThresholds | None = None) -> dict[str, Any]:
    """执行数据契约校验；返回 {"ok", "errors", "warnings", "metrics", "thresholds"}。"""
    thresholds = thresholds or ContractThresholds()
    now = now or datetime.now(timezone.utc)
    errors: list[dict[str, Any]] = []
    warnings: list[str] = []

    if len(records) < thresholds.min_records:
        errors.append({"code": "min_records", "message": f"记录数 {len(records)} < {thresholds.min_records}"})

    validated: list[RegionRecordModel] = []
    for index, record in enumerate(records):
        try:
            validated.append(RegionRecordModel.model_validate(record))
        except ValidationError as exc:
            for issue in exc.errors():
                errors.append({
                    "code": "schema_error",
                    "index": index,
                    "key": record_key(record) if isinstance(record, Mapping) else str(index),
                    "field": ".".join(str(x) for x in issue.get("loc", ())),
                    "message": str(issue.get("msg")),
                })

    dict_records = [r for r in records if isinstance(r, Mapping)]
    total = len(dict_records)
    counts = Counter(str(r.get("level") or "") for r in dict_records)
    coverage: dict[str, float] = {}
    for field in REQUIRED_FIELDS:
        present = sum(1 for r in dict_records if r.get(field) not in (None, "", []))
        coverage[field] = round(present / total, 4) if total else 0.0
        if coverage[field] < thresholds.required_coverage:
            errors.append({
                "code": "field_coverage",
                "field": field,
                "message": f"{field} 覆盖率 {coverage[field]} < {thresholds.required_coverage}",
            })

    code_cov = sum(1 for r in dict_records if r.get("code")) / total if total else 0.0
    alias_cov = sum(1 for r in dict_records if r.get("aliases")) / total if total else 0.0
    parent_cov = sum(1 for r in dict_records if r.get("parent_code")) / total if total else 0.0
    coverage.update({
        "code": round(code_cov, 4),
        "aliases": round(alias_cov, 4),
        "parent_code": round(parent_cov, 4),
    })
    if code_cov < thresholds.min_code_coverage:
        errors.append({"code": "coverage_code", "message": f"code 覆盖率 {code_cov:.4f} < {thresholds.min_code_coverage}"})
    if alias_cov < thresholds.min_alias_coverage:
        errors.append({"code": "coverage_alias", "message": f"aliases 覆盖率 {alias_cov:.4f} < {thresholds.min_alias_coverage}"})
    if parent_cov < thresholds.min_parent_code_coverage:
        errors.append({"code": "coverage_parent", "message": f"parent_code 覆盖率 {parent_cov:.4f} < {thresholds.min_parent_code_coverage}"})

    keys = [record_key(r) for r in dict_records]
    duplicate_keys = sorted(k for k, cnt in Counter(keys).items() if cnt > 1)
    if duplicate_keys:
        errors.append({"code": "duplicate_keys", "keys": duplicate_keys[:20], "count": len(duplicate_keys)})

    province_codes = {str(r.get("code")) for r in dict_records
                      if r.get("level") == "province" and r.get("code")}
    orphan_parents = []
    unknown_parent_codes: set[str] = set()
    for rec in dict_records:
        if rec.get("level") != "city":
            continue
        parent = str(rec.get("parent_code") or "")
        if not parent or parent not in province_codes or not rec.get("province_name"):
            orphan_parents.append(record_key(rec))
            if parent and parent not in province_codes:
                unknown_parent_codes.add(parent)
    if orphan_parents:
        errors.append({"code": "orphan_parent", "count": len(orphan_parents), "keys": orphan_parents[:20]})
    if unknown_parent_codes:
        errors.append({"code": "unknown_parent_codes", "codes": sorted(unknown_parent_codes)})

    source_commits = sorted({str(r.get("source_commit") or "") for r in dict_records})
    if len(source_commits) > 1:
        errors.append({"code": "source_commit_not_pinned", "values": source_commits[:5]})
    if source_commit and source_commits and (len(source_commits) != 1 or source_commits[0] != source_commit):
        errors.append({"code": "source_commit_mismatch", "expected": source_commit, "actual": source_commits[:5]})
    unpinned_urls = [record_key(r) for r in dict_records
                     if not r.get("source_url") or str(r.get("source_commit") or "") not in str(r.get("source_url") or "")]
    if unpinned_urls:
        errors.append({"code": "source_url_not_commit_pinned", "count": len(unpinned_urls),
                       "keys": unpinned_urls[:20]})
    licenses = sorted({str(r.get("license") or "") for r in dict_records})
    if len(licenses) > 1 or any(not x for x in licenses):
        errors.append({"code": "license_inconsistent", "values": licenses[:5]})
    if manifest is not None:
        manifest_commit = str(manifest.get("commit_sha") or (manifest.get("source") or {}).get("commit_sha") or "")
        if manifest_commit and source_commits and source_commits[0] != manifest_commit:
            errors.append({"code": "manifest_commit_mismatch", "manifest": manifest_commit,
                           "data": source_commits[:2]})
        manifest_license = str((manifest.get("source") or {}).get("license") or "")
        if manifest_license and licenses and licenses != [manifest_license]:
            errors.append({"code": "manifest_license_mismatch", "manifest": manifest_license, "data": licenses})

    fetched_times = []
    freshness_errors: list[dict[str, Any]] = []
    for index, rec in enumerate(dict_records):
        try:
            fetched = _parse_iso(str(rec.get("fetched_at") or ""))
        except ValueError:
            freshness_errors.append({"index": index, "message": "fetched_at 不可解析"})
            continue
        fetched_times.append(fetched)
        age = now - fetched
        if age > timedelta(days=thresholds.max_age_days):
            freshness_errors.append({"index": index, "message": f"freshness exceeded: age={age.days}d"})
        if age < -timedelta(days=thresholds.max_future_skew_days):
            freshness_errors.append({"index": index, "message": "fetched_at 晚于当前时间过多"})
    if freshness_errors:
        errors.append({"code": "freshness", "count": len(freshness_errors),
                       "samples": freshness_errors[:5]})
    freshness = {
        "max_age_days": thresholds.max_age_days,
        "max_future_skew_days": thresholds.max_future_skew_days,
        "checked_at": now.isoformat(),
        "oldest_age_days": round((now - min(fetched_times)).total_seconds() / 86400, 2) if fetched_times else None,
        "newest_age_days": round((now - max(fetched_times)).total_seconds() / 86400, 2) if fetched_times else None,
    }

    source_files = sorted({str(r.get("source_file") or "") for r in dict_records})
    source_repos = sorted({
        f"{urlparse(str(r.get('source_url') or '')).scheme}://{urlparse(str(r.get('source_url') or '')).netloc}"
        for r in dict_records if r.get("source_url")
    })
    levels = sorted(counts)
    if len(levels) < thresholds.min_levels:
        errors.append({"code": "level_diversity", "levels": levels, "min": thresholds.min_levels})
    if len(source_files) < thresholds.min_source_files:
        errors.append({"code": "source_file_diversity", "source_files": source_files,
                       "min": thresholds.min_source_files})
    if len(source_repos) <= 1:
        warnings.append("single_source_repo")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "record_count": len(records),
            "validated_count": len(validated),
            "by_level": dict(counts),
            "field_coverage": coverage,
            "duplicate_keys": duplicate_keys,
            "duplicate_key_count": len(duplicate_keys),
            "orphan_parent_count": len(orphan_parents),
            "unknown_parent_codes": sorted(unknown_parent_codes),
            "source_commits": source_commits,
            "licenses": licenses,
            "source_files": source_files,
            "source_repos": source_repos,
            "levels": levels,
            "freshness": freshness,
        },
        "thresholds": asdict(thresholds),
    }


def snapshot_records(records: list[dict]) -> dict[str, Any]:
    """生成轻量基线快照（key -> 字段哈希），用于后续增量 diff。"""
    snapshot: dict[str, Any] = {"record_count": len(records), "records": {}}
    for record in records:
        key = record_key(record)
        snapshot["records"][key] = {
            "level": record.get("level"),
            "canonical_name": record.get("canonical_name"),
            "fields": {
                field: hashlib.sha256(json.dumps(record.get(field), ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
                for field in DIFF_FIELDS
            },
        }
    return snapshot


def diff_snapshots(previous: Mapping[str, Any] | None, current: Mapping[str, Any]) -> dict[str, Any]:
    """比较上一版快照与当前快照，输出新增/删除/变更字段。"""
    if previous is None:
        return {"previous_present": False, "added_count": len(current.get("records") or {}),
                "removed_count": 0, "changed_count": 0, "added": sorted(current.get("records") or {})[:50],
                "removed": [], "changed": []}
    old_records = previous.get("records") or {}
    new_records = current.get("records") or {}
    old_keys, new_keys = set(old_records), set(new_records)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    changed = []
    for key in sorted(old_keys & new_keys):
        old_fields = (old_records[key] or {}).get("fields") or {}
        new_fields = (new_records[key] or {}).get("fields") or {}
        diff_fields = sorted(f for f in DIFF_FIELDS if old_fields.get(f) != new_fields.get(f))
        if diff_fields:
            changed.append({"key": key, "fields": diff_fields})
    return {
        "previous_present": True,
        "added_count": len(added),
        "removed_count": len(removed),
        "changed_count": len(changed),
        "added": added[:50],
        "removed": removed[:50],
        "changed": changed[:50],
        "record_count_delta": int(current.get("record_count") or 0) - int(previous.get("record_count") or 0),
    }
