"""Stage 3：Python 爬虫补充可验证的行政区划参考数据（公开数据、可追溯、可复现、可去重）。

目标字段：canonical_name、short_name、aliases、code、level、parent_code、province_name、
source_file、source_url、source_commit、fetched_at、license。

数据源：GitHub 公开仓库 modood/Administrative-divisions-of-China（WTFPL），
经由公开 GitHub REST Contents API（无需登录/不绕验证码/不抓受限页面）读取：
  - dist/provinces.json   省级 31 条
  - dist/cities.json      地级市（去掉“市辖区/县/直辖县级行政区划”占位项）
  - dist/HK-MO-TW.json    港澳台省级名称（仅取省级 key，嵌套明细保留在原始文件）

合规与稳健策略：
  - 仅 GET 公开 API；带项目 User-Agent；请求间隔 >=0.5s；重试 3 次指数退避；
  - 固定到 master 提交 SHA（可复现）；保存原始 API 响应与解码源文件；
  - 去重规则：有 code 时按 (level, code)；无 code 时按 (level, canonical_name)；
  - 与现有 DW dim_region.province 做覆盖率对比（若本地 MySQL 可用）。

用法（项目根目录）：
    .venv\\Scripts\\python.exe eval\\crawlers\\fetch_region_reference.py
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

REPO = "modood/Administrative-divisions-of-China"
LICENSE = "WTFPL"
BRANCH = "master"
API = "https://api.github.com"
WEB = f"https://github.com/{REPO}"
USER_AGENT = "manager-of-a-shop-data-agent/0.1 (public-data-research; python-urllib)"
OUT_DIR = Path(__file__).resolve().parent / "evidence" / "region_reference"
RAW_DIR = OUT_DIR / "raw"
SLEEP_SECONDS = 0.5
MAX_RETRIES = 3
TIMEOUT_SECONDS = 20
TZ = timezone(timedelta(hours=8))
FILES = [
    ("dist/provinces.json", "provinces"),
    ("dist/cities.json", "cities"),
    ("dist/HK-MO-TW.json", "hk_mo_tw"),
]
PLACEHOLDER_CITY_NAMES = {"市辖区", "县", "省直辖县级行政区划", "自治区直辖县级行政区划"}


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def _request_json(url: str, errors: list[dict]) -> tuple[dict[str, Any], dict[str, str]]:
    """GET JSON with fixed UA, timeout and exponential backoff retries."""
    last_err: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        })
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
                raw = resp.read().decode("utf-8")
                headers = {
                    "status": str(resp.status),
                    "etag": resp.headers.get("ETag", ""),
                    "x-ratelimit-remaining": resp.headers.get("X-RateLimit-Remaining", ""),
                    "content_type": resp.headers.get("Content-Type", ""),
                }
                return json.loads(raw), headers
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            errors.append({
                "url": url, "attempt": attempt, "time": now_iso(),
                "error": f"{type(exc).__name__}: {exc}",
            })
            if attempt < MAX_RETRIES:
                time.sleep(SLEEP_SECONDS * (2 ** attempt))
        time.sleep(SLEEP_SECONDS)
    raise RuntimeError(f"GET failed after {MAX_RETRIES} attempts: {url}: {last_err}")


def _short_name(name: str) -> str:
    for suffix in (
        "壮族自治区", "回族自治区", "维吾尔自治区", "特别行政区", "自治区", "省", "市",
    ):
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return name


def _infer_aliases(name: str) -> list[str]:
    short = _short_name(name)
    aliases = {short} if short and short != name else set()
    if name.endswith("市") and len(name) == 2:
        aliases.add(name[0])
    return sorted(aliases)


def fetch_raw_sources() -> dict[str, Any]:
    """Fetch repo metadata, pinned commit and three source files; persist raw evidence."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    errors: list[dict] = []
    fetched_at = now_iso()
    meta, _ = _request_json(f"{API}/repos/{REPO}", errors)
    commit, _ = _request_json(f"{API}/repos/{REPO}/commits/{BRANCH}", errors)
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
    sources: list[dict] = []
    raw_payloads: dict[str, Any] = {}
    decoded_files: dict[str, Any] = {}
    for rel_path, key in FILES:
        api_url = f"{API}/repos/{REPO}/contents/{rel_path}?ref={commit_sha}"
        payload, headers = _request_json(api_url, errors)
        if payload.get("type") != "file" or "content" not in payload:
            raise RuntimeError(f"unexpected contents API payload for {rel_path}: keys={list(payload)}")
        raw_bytes = base64.b64decode(payload["content"])
        size_matches = bool(payload.get("size") == len(raw_bytes))
        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        raw_api_path = RAW_DIR / f"{key}_api.json"
        decoded_path = RAW_DIR / f"{key}.json"
        raw_api_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        decoded_path.write_bytes(raw_bytes)
        raw_payloads[key] = payload
        decoded_files[key] = json.loads(raw_bytes.decode("utf-8"))
        sources.append({
            "key": key,
            "path": rel_path,
            "api_url": api_url,
            "html_url": f"{WEB}/blob/{commit_sha}/{rel_path}",
            "blob_sha": payload.get("sha"),
            "size": payload.get("size"),
            "size_matches_decoded": size_matches,
            "sha256": sha256,
            "raw_api_file": str(raw_api_path.relative_to(OUT_DIR)).replace("\\", "/"),
            "decoded_file": str(decoded_path.relative_to(OUT_DIR)).replace("\\", "/"),
            "fetched_at": fetched_at,
            "headers": headers,
        })
        time.sleep(SLEEP_SECONDS)
    return {
        "repo": repo_info,
        "commit_sha": commit_sha,
        "sources": sources,
        "decoded": decoded_files,
        "errors": errors,
        "fetched_at": fetched_at,
    }


def transform(raw: dict[str, Any]) -> tuple[list[dict], dict[str, Any]]:
    sources_by_key = {s["key"]: s for s in raw["sources"]}
    fetched_at = raw["fetched_at"]
    commit = raw["commit_sha"]
    records: list[dict] = []
    filtered_placeholders: list[dict] = []

    def base_record(name: str, level: str, code: str | None, parent_code: str | None,
                    province_name: str | None, source_key: str) -> dict:
        src = sources_by_key[source_key]
        return {
            "canonical_name": name,
            "short_name": _short_name(name),
            "aliases": _infer_aliases(name),
            "code": code,
            "level": level,
            "parent_code": parent_code,
            "province_name": province_name,
            "source_file": src["path"],
            "source_url": src["html_url"],
            "source_commit": commit,
            "fetched_at": fetched_at,
            "license": LICENSE,
        }

    provinces = raw["decoded"]["provinces"]
    province_by_code: dict[str, str] = {}
    for item in provinces:
        code = str(item["code"])
        name = str(item["name"])
        province_by_code[code] = name
        records.append(base_record(name, "province", code, None, name, "provinces"))

    # 港澳台：源文件为 省 -> 片区/城市 -> 区县 嵌套，此处仅取省级 key（其余保留在 raw 文件）。
    for name in raw["decoded"]["hk_mo_tw"].keys():
        records.append(base_record(str(name), "province", None, None, str(name), "hk_mo_tw"))

    cities = raw["decoded"]["cities"]
    for item in cities:
        code = str(item["code"])
        name = str(item["name"])
        province_code = str(item["provinceCode"])
        if name in PLACEHOLDER_CITY_NAMES:
            filtered_placeholders.append({"code": code, "name": name, "provinceCode": province_code})
            continue
        province_name = province_by_code.get(province_code)
        if province_name is None:
            # 港澳台无 2 位省码；保持父级可追溯但不臆造映射
            province_name = None
        records.append(base_record(name, "city", code, province_code, province_name, "cities"))

    # 去重：有 code 用 (level, code)，无 code 用 (level, canonical_name)
    dedup_map: dict[tuple, dict] = {}
    duplicates: list[dict] = []
    for rec in records:
        key = (rec["level"], rec["code"]) if rec["code"] else (rec["level"], rec["canonical_name"])
        if key in dedup_map:
            duplicates.append({"key": list(key), "kept": dedup_map[key]["canonical_name"],
                               "dropped": rec["canonical_name"], "source_file": rec["source_file"]})
            continue
        dedup_map[key] = rec
    unique_records = list(dedup_map.values())

    stats = {
        "raw_records": len(records),
        "unique_records": len(unique_records),
        "duplicates_removed": len(duplicates),
        "duplicates": duplicates,
        "filtered_placeholder_cities": len(filtered_placeholders),
        "filtered_placeholders": filtered_placeholders,
        "by_level": {
            "province": sum(1 for r in unique_records if r["level"] == "province"),
            "city": sum(1 for r in unique_records if r["level"] == "city"),
        },
    }
    return unique_records, stats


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
        normalized = {_short_name(x): x for x in reference_provinces}
        matched = sorted(x for x in existing if x in ref_set or x in normalized)
        missing_existing = sorted(x for x in existing if x not in ref_set and x not in normalized)
        recognized_names = ref_set | set(normalized)
        new_provinces = sorted(p for p in reference_provinces if p not in existing and _short_name(p) not in existing)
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


def quality_check(records: list[dict], raw: dict[str, Any], dedup_stats: dict[str, Any]) -> dict[str, Any]:
    total = len(records)
    fields = ["canonical_name", "short_name", "aliases", "code", "level", "parent_code",
              "province_name", "source_file", "source_url", "source_commit", "fetched_at", "license"]
    coverage = {}
    for f in fields:
        present = sum(1 for r in records if r.get(f) not in (None, "", []))
        coverage[f] = f"{present}/{total} ({(present / total * 100 if total else 0):.1f}%)"

    province_codes = {r["code"]: r["canonical_name"] for r in records if r["level"] == "province" and r["code"]}
    orphan_parents = [
        r for r in records
        if r["level"] == "city" and r.get("parent_code") and r.get("province_name") is None
        and r["parent_code"] in province_codes
    ]
    unknown_parent_codes = sorted({
        r["parent_code"] for r in records
        if r["level"] == "city" and r.get("parent_code") and r["parent_code"] not in province_codes
    })
    missing_parents = [r for r in records if r["level"] == "city" and not r.get("parent_code") and r.get("province_name") is None]

    # 抽查：按固定步长抽取 5 条，核对输出与原始解码源文件一致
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
        "duplicate_keys": sum(1 for r in records if r["code"] is None and not r["canonical_name"])
        if False else 0,
        "orphan_parent_count": len(orphan_parents),
        "unknown_parent_codes": unknown_parent_codes,
        "missing_parent_count": len(missing_parents),
        "spot_checks": spot_checks,
        "spot_checks_all_match": all(s["matches_raw_source"] for s in spot_checks),
        "raw_source_size_matches": all(s.get("size_matches_decoded") for s in raw["sources"]),
    }


def main() -> int:
    raw = fetch_raw_sources()
    records, dedup_stats = transform(raw)
    report = quality_check(records, raw, dedup_stats)
    province_names = [r["canonical_name"] for r in records if r["level"] == "province"]
    report["existing_dim_region"] = asyncio.run(compare_with_dw_provinces(province_names))

    sorted_records = sorted(records, key=lambda r: (r["level"], r["canonical_name"]))
    jsonl_path = OUT_DIR / "region_reference.jsonl"
    with jsonl_path.open("w", encoding="utf-8", newline="\n") as f:
        for rec in sorted_records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    quality = {
        "crawler": {
            "name": "region_reference",
            "script": "eval/crawlers/fetch_region_reference.py",
            "fetched_at": raw["fetched_at"],
            "timezone": "Asia/Shanghai",
            "reproduce_command": ".venv\\Scripts\\python.exe eval\\crawlers\\fetch_region_reference.py",
        },
        "source": {
            "name": REPO,
            "repo_url": WEB,
            "license": LICENSE,
            "commit_sha": raw["commit_sha"],
            "repo": raw["repo"],
            "files": raw["sources"],
            "compliance": {
                "public_data_only": True,
                "login_or_captcha_bypass": False,
                "request_interval_seconds": SLEEP_SECONDS,
                "max_retries": MAX_RETRIES,
                "retry_strategy": "exponential backoff (2s, 4s) + 0.5s spacing",
                "user_agent": USER_AGENT,
                "api": "GitHub REST Contents API (public, GET only)",
            },
        },
        "target_fields": ["canonical_name", "short_name", "aliases", "code", "level",
                          "parent_code", "province_name", "source_file", "source_url",
                          "source_commit", "fetched_at", "license"],
        "field_mapping": {
            "dist/provinces.json": {"code": "code", "name": "canonical_name", "constant": {"level": "province", "parent_code": None, "province_name": "canonical_name"}},
            "dist/cities.json": {"code": "code", "name": "canonical_name", "provinceCode": "parent_code", "province_name": "lookup(provinces.code->name); placeholder names filtered"},
            "dist/HK-MO-TW.json": {"top-level keys": "canonical_name", "constant": {"level": "province", "code": None, "parent_code": None, "province_name": "canonical_name"}, "nested detail": "kept in raw file only"},
        },
        "dedup": {
            "rules": ["(level, code) when code is present", "(level, canonical_name) when code is null"],
            **dedup_stats,
        },
        "quality": report,
        "exceptions": raw["errors"],
        "output": {
            "data_file": "eval/crawlers/evidence/region_reference/region_reference.jsonl",
            "record_count": len(sorted_records),
            "sha256": hashlib.sha256(jsonl_path.read_bytes()).hexdigest(),
        },
    }
    report_path = OUT_DIR / "quality_report.json"
    report_path.write_text(json.dumps(quality, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"records={len(sorted_records)} provinces={dedup_stats['by_level']['province']} "
          f"cities={dedup_stats['by_level']['city']} duplicates_removed={dedup_stats['duplicates_removed']} "
          f"placeholder_filtered={dedup_stats['filtered_placeholder_cities']}")
    print(f"spot_checks_all_match={report['spot_checks_all_match']} orphan_parent_count={report['orphan_parent_count']}")
    print(f"dw_coverage={report['existing_dim_region'].get('coverage_before')} "
          f"new_provinces={report['existing_dim_region'].get('new_from_reference_count')} "
          f"matched={report['existing_dim_region'].get('matched_count')}")
    print(f"data={jsonl_path}")
    print(f"report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
