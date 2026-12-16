"""公开行政区划参考数据爬虫（证据型：manifest + raw 快照 + 可离线回放）。

数据源：GitHub 公开仓库 modood/Administrative-divisions-of-China（WTFPL），
经由公开 GitHub REST Contents API（无需登录/不绕验证码）读取：
  - dist/provinces.json   省级 31 条
  - dist/cities.json      地级市（过滤“市辖区/县/直辖县级行政区划”占位项）
  - dist/HK-MO-TW.json    港澳台省级名称（嵌套明细保留在原始文件）

用法（项目根目录）：
    .venv\\Scripts\\python.exe eval\\crawlers\\fetch_region_reference.py
离线回放（不联网）：
    .venv\\Scripts\\python.exe eval\\crawlers\\replay_region_reference.py
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from eval.crawlers.evidence_http import (  # noqa: E402
    DEFAULT_MAX_RETRIES,
    DEFAULT_SLEEP_SECONDS,
    DEFAULT_USER_AGENT,
    FetchError,
    now_iso,
    request_json,
)
from eval.crawlers.region_reference_pipeline import (  # noqa: E402
    PARSER_VERSION,
    ParserError,
    build_manifest,
    serialize_records,
    sha256_hex,
    transform_records,
)

REPO = "modood/Administrative-divisions-of-China"
LICENSE = "WTFPL"
BRANCH = "master"
API = "https://api.github.com"
WEB = f"https://github.com/{REPO}"
OUT_DIR = Path(__file__).resolve().parent / "evidence" / "region_reference"
FILES = [
    ("dist/provinces.json", "provinces"),
    ("dist/cities.json", "cities"),
    ("dist/HK-MO-TW.json", "hk_mo_tw"),
]
TARGET_FIELDS = [
    "canonical_name", "short_name", "aliases", "code", "level",
    "parent_code", "province_name", "source_file", "source_url",
    "source_commit", "fetched_at", "license",
]
FIELD_MAPPING = {
    "dist/provinces.json": {
        "code": "code", "name": "canonical_name",
        "constant": {"level": "province", "parent_code": None, "province_name": "canonical_name"},
    },
    "dist/cities.json": {
        "code": "code", "name": "canonical_name", "provinceCode": "parent_code",
        "province_name": "lookup(provinces.code->name); placeholder names filtered",
    },
    "dist/HK-MO-TW.json": {
        "top-level keys": "canonical_name",
        "constant": {"level": "province", "code": None, "parent_code": None,
                     "province_name": "canonical_name"},
        "nested detail": "kept in raw file only",
    },
}


def _fetch_all_sources(*, errors: list[dict], opener: Callable[..., Any] | None = None,
                       sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """先把全部 HTTP 响应取回内存；任一失败直接抛 FetchError，不写任何证据文件。"""
    fetched_at = now_iso()
    meta, _ = request_json(f"{API}/repos/{REPO}", errors=errors, opener=opener, sleep=sleep)
    commit, _ = request_json(f"{API}/repos/{REPO}/commits/{BRANCH}", errors=errors, opener=opener, sleep=sleep)
    commit_sha = commit["sha"]
    repo_info = {
        "full_name": meta.get("full_name"),
        "html_url": meta.get("html_url"),
        "default_branch": meta.get("default_branch"),
        "license_spdx": (meta.get("license") or {}).get("spdx_id"),
        "description": meta.get("description"),
        "commit_sha": commit_sha,
        "commit_date": (commit.get("commit") or {}).get("committer", {}).get("date"),
    }
    fetched_files: list[dict[str, Any]] = []
    for rel_path, key in FILES:
        api_url = f"{API}/repos/{REPO}/contents/{rel_path}?ref={commit_sha}"
        payload, headers = request_json(api_url, errors=errors, opener=opener, sleep=sleep)
        if payload.get("type") != "file" or "content" not in payload:
            raise FetchError(f"unexpected contents API payload for {rel_path}: keys={list(payload)}")
        raw_bytes = base64.b64decode(payload["content"])
        decoded_sha = sha256_hex(raw_bytes)
        raw_api_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        fetched_files.append({
            "key": key,
            "path": rel_path,
            "api_url": api_url,
            "html_url": f"{WEB}/blob/{commit_sha}/{rel_path}",
            "blob_sha": payload.get("sha"),
            "size": payload.get("size"),
            "size_matches_decoded": bool(payload.get("size") == len(raw_bytes)),
            "sha256": decoded_sha,
            "decoded_sha256": decoded_sha,
            "raw_api_sha256": sha256_hex(raw_api_bytes),
            "raw_api_file": f"raw/{key}_api.json",
            "decoded_file": f"raw/{key}.json",
            "fetched_at": fetched_at,
            "headers": headers,
            "http": {"status": headers.get("status", ""), "headers": headers},
            "raw_api_bytes": raw_api_bytes,
            "decoded_bytes": raw_bytes,
            "decoded": json.loads(raw_bytes.decode("utf-8")),
        })
    return {"repo_info": repo_info, "commit_sha": commit_sha, "fetched_at": fetched_at,
            "files": fetched_files, "errors": errors}


def quality_check(records: list[dict], raw: dict[str, Any], dedup_stats: dict[str, Any]) -> dict[str, Any]:
    total = len(records)
    fields = TARGET_FIELDS
    coverage = {}
    for field in fields:
        present = sum(1 for r in records if r.get(field) not in (None, "", []))
        coverage[field] = f"{present}/{total} ({(present / total * 100 if total else 0):.1f}%)"

    province_codes = {r["code"]: r["canonical_name"] for r in records if r["level"] == "province" and r["code"]}
    orphan_parents = [
        r for r in records
        if r["level"] == "city" and r.get("parent_code") and r.get("province_name") is None
    ]
    unknown_parent_codes = sorted({
        r["parent_code"] for r in records
        if r["level"] == "city" and r.get("parent_code") and r["parent_code"] not in province_codes
    })
    missing_parents = [r for r in records if r["level"] == "city" and not r.get("province_name")]

    decoded = raw["decoded"]
    provinces_raw = {str(x["name"]): str(x["code"]) for x in decoded["provinces"]}
    cities_raw = {
        (str(x["code"]), str(x["name"]), str(x["provinceCode"])) for x in decoded["cities"]
    }
    hk_names = set(decoded["hk_mo_tw"].keys())
    ordered = sorted(records, key=lambda r: (r["level"], r["canonical_name"]))
    step = max(1, len(ordered) // 5)
    samples = ordered[::step][:5]
    spot_checks = []
    for sample in samples:
        if sample["level"] == "province" and sample["code"]:
            ok = provinces_raw.get(sample["canonical_name"]) == sample["code"]
            raw_ref = f"{sample['source_file']}#name={sample['canonical_name']}"
        elif sample["level"] == "province":
            ok = sample["canonical_name"] in hk_names and sample["code"] is None
            raw_ref = f"{sample['source_file']}#key={sample['canonical_name']}"
        else:
            ok = (str(sample["code"]), sample["canonical_name"], str(sample["parent_code"])) in cities_raw
            raw_ref = f"{sample['source_file']}#code={sample['code']}"
        spot_checks.append({
            "canonical_name": sample["canonical_name"],
            "level": sample["level"],
            "code": sample["code"],
            "parent_code": sample["parent_code"],
            "source_file": sample["source_file"],
            "source_url": sample["source_url"],
            "raw_ref": raw_ref,
            "matches_raw_source": ok,
        })
    return {
        "record_count": total,
        "by_level": dedup_stats["by_level"],
        "field_coverage": coverage,
        "duplicate_keys": 0,
        "orphan_parent_count": len(orphan_parents),
        "unknown_parent_codes": unknown_parent_codes,
        "missing_parent_count": len(missing_parents),
        "spot_checks": spot_checks,
        "spot_checks_all_match": all(s["matches_raw_source"] for s in spot_checks),
        "raw_source_size_matches": all(s.get("size_matches_decoded") for s in raw["sources"]),
    }


async def compare_with_dw_provinces(reference_provinces: list[str]) -> dict[str, Any]:
    """可选：与本地 DW dim_region.province 做覆盖对比（DB 不可用不影响爬虫产出）。"""
    result: dict[str, Any] = {"query": "SELECT DISTINCT province FROM dim_region WHERE province IS NOT NULL AND province <> ''"}
    try:
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine
        from urllib.parse import quote_plus

        from app.config.app_config import app_config

        cfg = app_config.db_dw
        url = f"mysql+asyncmy://{cfg.user}:{quote_plus(cfg.password)}@{cfg.host}:{cfg.port}/{cfg.database}?charset=utf8mb4"
        engine = create_async_engine(url)
        try:
            async with engine.connect() as conn:
                rows = (await conn.execute(text(result["query"]))).scalars().all()
        finally:
            await engine.dispose()
        existing = sorted({str(x).strip() for x in rows if str(x).strip()})
        ref_set = set(reference_provinces)
        normalized = {r[:2] if r.endswith("省") else r for r in reference_provinces}
        normalized_short = {
            name: name for name in reference_provinces
        }
        matched = sorted(x for x in existing if x in ref_set or x in {name[:-1] for name in reference_provinces if name.endswith("省")})
        missing_existing = sorted(x for x in existing if x not in ref_set and x not in normalized)
        recognized_names = ref_set | set(normalized_short)
        new_provinces = sorted(p for p in reference_provinces if p not in existing and p[:-1] not in existing)
        result.update({
            "available": True,
            "existing_provinces": existing,
            "existing_count": len(existing),
            "reference_provinces": len(reference_provinces),
            "matched_count": len(matched),
            "matched": matched,
            "missing_existing_not_in_reference": missing_existing,
            "new_from_reference": new_provinces,
            "new_from_reference_count": len(new_provinces),
            "coverage_before": f"{len(matched)}/{len(reference_provinces)}",
            "coverage_after_reference": "34/34" if len(reference_provinces) == 34 else f"{len(recognized_names)}/34",
        })
    except Exception as exc:  # noqa: BLE001
        result.update({"available": False, "error": f"{type(exc).__name__}: {exc}"})
    return result


def run_fetch(evidence_dir: Path = OUT_DIR, *, opener: Callable[..., Any] | None = None,
              sleep: Callable[[float], None] = time.sleep, compare_dw: bool = True) -> dict[str, Any]:
    """执行抓取、解析、写入证据与 manifest；失败在写入前抛出，不覆盖已有产物。"""
    evidence_dir = Path(evidence_dir)
    raw_dir = evidence_dir / "raw"
    errors: list[dict] = []
    fetched = _fetch_all_sources(errors=errors, opener=opener, sleep=sleep)
    files = fetched["files"]

    public_files = [
        {k: v for k, v in entry.items() if k not in ("raw_api_bytes", "decoded_bytes", "decoded")}
        for entry in files
    ]
    payloads = {entry["key"]: entry["decoded"] for entry in files}
    sources_by_key = {
        entry["key"]: {"path": entry["path"], "html_url": entry["html_url"]} for entry in files
    }
    records, dedup_stats = transform_records(
        payloads, sources_by_key,
        fetched_at=fetched["fetched_at"], commit_sha=fetched["commit_sha"])
    sorted_records = sorted(records, key=lambda r: (r["level"], r["canonical_name"]))
    output_bytes = serialize_records(sorted_records)
    output_sha = sha256_hex(output_bytes)

    raw_meta = {
        "decoded": payloads,
        "sources": public_files,
        "commit_sha": fetched["commit_sha"],
        "fetched_at": fetched["fetched_at"],
    }
    quality = quality_check(sorted_records, raw_meta, dedup_stats)
    province_names = [r["canonical_name"] for r in sorted_records if r["level"] == "province"]
    if compare_dw:
        quality["existing_dim_region"] = asyncio.run(compare_with_dw_provinces(province_names))
    else:
        quality["existing_dim_region"] = {"available": False, "error": "compare_dw disabled"}

    compliance = {
        "public_data_only": True,
        "login_or_captcha_bypass": False,
        "request_interval_seconds": DEFAULT_SLEEP_SECONDS,
        "max_retries": DEFAULT_MAX_RETRIES,
        "retry_strategy": "exponential backoff (2s, 4s) + 0.5s spacing",
        "user_agent": DEFAULT_USER_AGENT,
        "api": "GitHub REST Contents API (public, GET only)",
    }
    manifest = build_manifest(
        repo_info=fetched["repo_info"], commit_sha=fetched["commit_sha"], files=public_files,
        output_sha256=output_sha, record_count=len(sorted_records),
        by_level=dedup_stats["by_level"], fetched_at=fetched["fetched_at"],
        field_mapping=FIELD_MAPPING, compliance=compliance, target_fields=TARGET_FIELDS,
    )
    quality_report = {
        "crawler": {
            "name": "region_reference",
            "script": "eval/crawlers/fetch_region_reference.py",
            "parser_version": PARSER_VERSION,
            "fetched_at": fetched["fetched_at"],
            "timezone": "Asia/Shanghai",
            "reproduce_command": ".venv\\Scripts\\python.exe eval\\crawlers\\fetch_region_reference.py",
        },
        "parser_version": PARSER_VERSION,
        "source": {
            "name": REPO,
            "repo_url": WEB,
            "license": LICENSE,
            "commit_sha": fetched["commit_sha"],
            "repo": fetched["repo_info"],
            "files": public_files,
            "compliance": compliance,
        },
        "target_fields": TARGET_FIELDS,
        "field_mapping": FIELD_MAPPING,
        "dedup": {
            "rules": ["(level, code) when code is present", "(level, canonical_name) when code is null"],
            **dedup_stats,
        },
        "quality": quality,
        "exceptions": errors,
        "output": {
            "data_file": "eval/crawlers/evidence/region_reference/region_reference.jsonl",
            "record_count": len(sorted_records),
            "sha256": output_sha,
        },
    }

    # 所有内存步骤成功后一次性落盘；失败不会覆盖已有证据。
    evidence_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)
    for entry in files:
        (evidence_dir / entry["raw_api_file"]).write_bytes(entry["raw_api_bytes"])
        (evidence_dir / entry["decoded_file"]).write_bytes(entry["decoded_bytes"])
    (evidence_dir / "region_reference.jsonl").write_bytes(output_bytes)
    (evidence_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (evidence_dir / "quality_report.json").write_text(
        json.dumps(quality_report, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "record_count": len(sorted_records),
        "output_sha256": output_sha,
        "manifest": manifest,
        "quality_report": quality_report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="抓取公开行政区划参考数据并生成 manifest/回放证据")
    parser.add_argument("--evidence-dir", default=str(OUT_DIR))
    parser.add_argument("--skip-dw-compare", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = run_fetch(Path(args.evidence_dir), compare_dw=not args.skip_dw_compare)
    except (FetchError, ParserError) as exc:
        print(f"[FAIL] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    report = result["quality_report"]
    quality = report["quality"]
    print(f"records={result['record_count']} provinces={quality['by_level']['province']} "
          f"cities={quality['by_level']['city']} duplicates_removed={report['dedup']['duplicates_removed']} "
          f"placeholder_filtered={report['dedup']['filtered_placeholder_cities']}")
    print(f"spot_checks_all_match={quality['spot_checks_all_match']} orphan_parent_count={quality['orphan_parent_count']}")
    print(f"dw_coverage={quality['existing_dim_region'].get('coverage_before')} "
          f"new_provinces={quality['existing_dim_region'].get('new_from_reference_count')} "
          f"matched={quality['existing_dim_region'].get('matched_count')}")
    print(f"parser_version={PARSER_VERSION} output_sha256={result['output_sha256']}")
    print(f"data={Path(args.evidence_dir) / 'region_reference.jsonl'}")
    print(f"manifest={Path(args.evidence_dir) / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
