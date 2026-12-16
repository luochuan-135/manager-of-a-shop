"""地区参考数据的纯解析/序列化/离线回放内核（无网络、无 IO 依赖可注入）。

与 `fetch_region_reference.py` 共享同一套 transform/serialize，保证 replay 与抓取产物一致。
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

PARSER_VERSION = "region-reference-parser-1.0.0"
REQUIRED_SOURCE_KEYS = ("provinces", "cities", "hk_mo_tw")
PLACEHOLDER_CITY_NAMES = {"市辖区", "县", "省直辖县级行政区划", "自治区直辖县级行政区划"}


class ParserError(ValueError):
    """raw 快照结构/字段缺失或类型漂移。"""


class ReplayError(RuntimeError):
    """离线回放校验失败基类。"""


class ParserVersionMismatch(ReplayError):
    """manifest 的 parser_version 与当前解析器不一致。"""


class ReplayHashMismatch(ReplayError):
    """回放输出与 manifest 记录的 sha256/记录数不一致。"""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _require_str(item: Mapping[str, Any], key: str, *, context: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ParserError(f"{context}: 缺少或非法字段 {key!r}")
    return value


def validate_raw_payloads(payloads: Mapping[str, Any]) -> None:
    if not isinstance(payloads, Mapping):
        raise ParserError("raw payloads 顶层必须是对象")
    for key in REQUIRED_SOURCE_KEYS:
        if key not in payloads:
            raise ParserError(f"raw payloads 缺少来源 key: {key}")
    provinces = payloads["provinces"]
    if not isinstance(provinces, list) or not provinces:
        raise ParserError("provinces 必须是非空数组")
    for index, item in enumerate(provinces):
        if not isinstance(item, Mapping):
            raise ParserError(f"provinces[{index}] 必须是对象")
        _require_str(item, "code", context=f"provinces[{index}]")
        _require_str(item, "name", context=f"provinces[{index}]")
    cities = payloads["cities"]
    if not isinstance(cities, list):
        raise ParserError("cities 必须是数组")
    for index, item in enumerate(cities):
        if not isinstance(item, Mapping):
            raise ParserError(f"cities[{index}] 必须是对象")
        for field in ("code", "name", "provinceCode"):
            _require_str(item, field, context=f"cities[{index}]")
    hk_mo_tw = payloads["hk_mo_tw"]
    if not isinstance(hk_mo_tw, Mapping) or not hk_mo_tw:
        raise ParserError("hk_mo_tw 必须是非空对象")
    for key in hk_mo_tw:
        if not isinstance(key, str) or not key.strip():
            raise ParserError("hk_mo_tw 省级 key 必须是非空字符串")


def _short_name(name: str) -> str:
    for suffix in ("壮族自治区", "回族自治区", "维吾尔自治区", "特别行政区", "自治区", "省", "市"):
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return name


def _infer_aliases(name: str) -> list[str]:
    short = _short_name(name)
    aliases = {short} if short and short != name else set()
    if name.endswith("市") and len(name) == 2:
        aliases.add(name[0])
    return sorted(aliases)


def transform_records(payloads: Mapping[str, Any], sources_by_key: Mapping[str, Mapping[str, Any]], *,
                      fetched_at: str, commit_sha: str) -> tuple[list[dict], dict[str, Any]]:
    """把 raw 解码数据规范化为统一记录；不触网、不依赖时间/路径外部状态。"""
    validate_raw_payloads(payloads)
    for key in REQUIRED_SOURCE_KEYS:
        src = sources_by_key.get(key)
        if not isinstance(src, Mapping) or not src.get("path") or not src.get("html_url"):
            raise ParserError(f"缺少来源元信息: {key}")

    def base_record(name: str, level: str, code: str | None, parent_code: str | None,
                    province_name: str, source_key: str) -> dict:
        src = sources_by_key[source_key]
        return {
            "canonical_name": name,
            "short_name": _short_name(name),
            "aliases": _infer_aliases(name),
            "code": code,
            "level": level,
            "parent_code": parent_code,
            "province_name": province_name,
            "source_file": str(src["path"]),
            "source_url": str(src["html_url"]),
            "source_commit": commit_sha,
            "fetched_at": fetched_at,
            "license": "WTFPL",
        }

    records: list[dict] = []
    province_by_code: dict[str, str] = {}
    for index, item in enumerate(payloads["provinces"]):
        code = str(item["code"])
        name = str(item["name"])
        if code in province_by_code:
            raise ParserError(f"provinces[{index}]: 重复省级 code={code}")
        province_by_code[code] = name
        records.append(base_record(name, "province", code, None, name, "provinces"))

    for name in payloads["hk_mo_tw"].keys():
        records.append(base_record(str(name), "province", None, None, str(name), "hk_mo_tw"))

    for index, item in enumerate(payloads["cities"]):
        code = str(item["code"])
        name = str(item["name"])
        province_code = str(item["provinceCode"])
        if name in PLACEHOLDER_CITY_NAMES:
            continue
        province_name = province_by_code.get(province_code)
        if province_name is None:
            raise ParserError(f"cities[{index}]: 未知 provinceCode={province_code!r}")
        records.append(base_record(name, "city", code, province_code, province_name, "cities"))

    # 去重：有 code 用 (level, code)，无 code 用 (level, canonical_name)
    dedup_map: dict[tuple, dict] = {}
    duplicates: list[dict] = []
    filtered_placeholders = [
        {"code": str(item["code"]), "name": str(item["name"]), "provinceCode": str(item["provinceCode"])}
        for item in payloads["cities"] if str(item["name"]) in PLACEHOLDER_CITY_NAMES
    ]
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


def serialize_records(records: list[dict]) -> bytes:
    """确定性地生成 jsonl 字节（先按 level/canonical_name 排序，UTF-8，LF）。"""
    ordered = sorted(records, key=lambda r: (str(r.get("level") or ""), str(r.get("canonical_name") or "")))
    lines = [json.dumps(rec, ensure_ascii=False) for rec in ordered]
    return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")


def build_manifest(*, repo_info: Mapping[str, Any], commit_sha: str, files: list[dict],
                   output_sha256: str, record_count: int, by_level: Mapping[str, int],
                   fetched_at: str, field_mapping: Mapping[str, Any],
                   compliance: Mapping[str, Any], target_fields: list[str]) -> dict[str, Any]:
    return {
        "manifest_version": 1,
        "parser_version": PARSER_VERSION,
        "generated_at": fetched_at,
        "fetched_at": fetched_at,
        "commit_sha": commit_sha,
        "source": {
            "name": "modood/Administrative-divisions-of-China",
            "repo_url": "https://github.com/modood/Administrative-divisions-of-China",
            "license": "WTFPL",
            "commit_sha": commit_sha,
            "repo": dict(repo_info),
        },
        "files": files,
        "target_fields": target_fields,
        "field_mapping": field_mapping,
        "compliance": compliance,
        "output": {
            "data_file": "region_reference.jsonl",
            "sha256": output_sha256,
            "record_count": record_count,
            "by_level": dict(by_level),
        },
    }


def replay_from_manifest(evidence_dir: Path) -> dict[str, Any]:
    """离线回放：校验 parser_version/manifest/raw 快照后重建规范化数据并比对 sha256。"""
    evidence_dir = Path(evidence_dir)
    manifest_path = evidence_dir / "manifest.json"
    if not manifest_path.exists():
        raise ReplayError(f"manifest 不存在: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_parser_version = manifest.get("parser_version")
    if manifest_parser_version != PARSER_VERSION:
        raise ParserVersionMismatch(
            f"parser_version 不一致: manifest={manifest_parser_version!r}, current={PARSER_VERSION!r}"
        )
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise ReplayError("manifest.files 缺失或为空")
    payloads: dict[str, Any] = {}
    sources_by_key: dict[str, dict] = {}
    for entry in files:
        if not isinstance(entry, Mapping):
            raise ReplayError("manifest.files 条目必须是对象")
        key = str(entry.get("key") or "")
        if not key:
            raise ReplayError("manifest.files 条目缺少 key")
        decoded_rel = str(entry.get("decoded_file") or "")
        if not decoded_rel:
            raise ReplayError(f"{key}: 缺少 decoded_file")
        decoded_path = evidence_dir / decoded_rel
        if not decoded_path.exists():
            raise ReplayError(f"{key}: raw 快照不存在: {decoded_path}")
        raw_bytes = decoded_path.read_bytes()
        expected_sha = entry.get("decoded_sha256") or entry.get("sha256")
        actual_sha = sha256_hex(raw_bytes)
        if expected_sha and actual_sha != expected_sha:
            raise ReplayError(f"{key}: raw 快照 sha256 不一致 expected={expected_sha} actual={actual_sha}")
        try:
            payloads[key] = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ReplayError(f"{key}: raw 快照不是合法 UTF-8 JSON: {exc}") from exc
        sources_by_key[key] = {"path": entry.get("path"), "html_url": entry.get("html_url")}

    commit_sha = str(manifest.get("commit_sha") or (manifest.get("source") or {}).get("commit_sha") or "")
    fetched_at = str(manifest.get("fetched_at") or manifest.get("generated_at") or "")
    if not commit_sha or not fetched_at:
        raise ReplayError("manifest 缺少 commit_sha 或 fetched_at")
    try:
        records, stats = transform_records(
            payloads, sources_by_key, fetched_at=fetched_at, commit_sha=commit_sha)
    except ParserError as exc:
        raise ReplayError(f"raw 快照解析失败: {exc}") from exc
    output_bytes = serialize_records(records)
    output_sha = sha256_hex(output_bytes)
    expected_output_sha = str((manifest.get("output") or {}).get("sha256") or "")
    if expected_output_sha != output_sha:
        raise ReplayHashMismatch(
            f"回放输出 sha256 不一致: manifest={expected_output_sha}, replay={output_sha}"
        )
    expected_count = (manifest.get("output") or {}).get("record_count")
    if expected_count is not None and int(expected_count) != len(records):
        raise ReplayHashMismatch(f"回放记录数不一致: manifest={expected_count}, replay={len(records)}")
    return {
        "ok": True,
        "parser_version": PARSER_VERSION,
        "record_count": len(records),
        "sha256": output_sha,
        "records": records,
        "stats": stats,
        "bytes": output_bytes,
        "manifest": manifest,
    }
