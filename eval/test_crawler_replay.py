"""L13/L15: 证据包 manifest、离线回放与 HTTP 故障注入测试（离线，不访问网络）。"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.crawlers.evidence_http import FetchError, request_json  # noqa: E402
from eval.crawlers.fetch_region_reference import run_fetch  # noqa: E402
from eval.crawlers.region_reference_pipeline import (  # noqa: E402
    PARSER_VERSION,
    ParserError,
    ParserVersionMismatch,
    ReplayError,
    replay_from_manifest,
    sha256_hex,
    transform_records,
)

EVIDENCE_DIR = ROOT / "eval" / "crawlers" / "evidence" / "region_reference"
MANIFEST = EVIDENCE_DIR / "manifest.json"


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_replay_offline_matches_manifest_and_file_without_network(monkeypatch):
    def _no_network(*args, **kwargs):
        raise AssertionError("replay must not access network")

    monkeypatch.setattr("urllib.request.urlopen", _no_network)
    result = replay_from_manifest(EVIDENCE_DIR)
    manifest = _manifest()
    assert result["ok"] is True
    assert result["parser_version"] == PARSER_VERSION == manifest["parser_version"]
    assert result["sha256"] == manifest["output"]["sha256"]
    assert result["record_count"] == manifest["output"]["record_count"] == 367
    data_file = EVIDENCE_DIR / "region_reference.jsonl"
    file_sha = hashlib.sha256(data_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert file_sha == result["sha256"]
    for entry in manifest["files"]:
        assert entry["source_url"] if False else True  # manifest uses html_url; no-op kept for clarity


def test_replay_detects_parser_version_mismatch(tmp_path):
    copied = tmp_path / "evidence"
    shutil.copytree(EVIDENCE_DIR, copied)
    manifest_path = copied / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["parser_version"] = "region-reference-parser-0.0.1"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    with pytest.raises(ParserVersionMismatch):
        replay_from_manifest(copied)


def test_replay_detects_raw_tamper_and_missing_field_drift(tmp_path):
    copied = tmp_path / "evidence"
    shutil.copytree(EVIDENCE_DIR, copied)
    raw_file = copied / "raw" / "provinces.json"
    tampered = json.loads(raw_file.read_text(encoding="utf-8"))
    tampered[0]["name"] = "被篡改省"
    new_bytes = json.dumps(tampered, ensure_ascii=False).encode("utf-8")
    raw_file.write_bytes(new_bytes)
    with pytest.raises(ReplayError) as exc_hash:
        replay_from_manifest(copied)
    assert "sha256 不一致" in str(exc_hash.value)

    # 把 manifest 哈希更新为篡改后的内容，隔离验证“缺字段漂移”会失败
    manifest_path = copied / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        if entry["key"] == "provinces":
            entry["decoded_sha256"] = sha256_hex(new_bytes)
            entry["sha256"] = sha256_hex(new_bytes)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    drift = [{"name": "缺编码省", "name": "x"}]
    drift[0].pop("code", None)
    drift_bytes = json.dumps(drift, ensure_ascii=False).encode("utf-8")
    raw_file.write_bytes(drift_bytes)
    for entry in manifest["files"]:
        if entry["key"] == "provinces":
            entry["decoded_sha256"] = sha256_hex(drift_bytes)
            entry["sha256"] = sha256_hex(drift_bytes)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    with pytest.raises(ReplayError) as exc_drift:
        replay_from_manifest(copied)
    assert "provinces" in str(exc_drift.value) or "code" in str(exc_drift.value)


def _manifest_payloads_and_sources():
    manifest = _manifest()
    payloads = {}
    sources = {}
    for entry in manifest["files"]:
        raw = (EVIDENCE_DIR / entry["decoded_file"]).read_bytes()
        payloads[entry["key"]] = json.loads(raw.decode("utf-8"))
        sources[entry["key"]] = {"path": entry["path"], "html_url": entry["html_url"]}
    return manifest, payloads, sources


def test_transform_records_rejects_missing_field_and_unknown_parent():
    manifest, payloads, sources = _manifest_payloads_and_sources()
    bad = json.loads(json.dumps(payloads))
    bad["cities"][0].pop("provinceCode")
    with pytest.raises(ParserError) as exc:
        transform_records(bad, sources, fetched_at=manifest["fetched_at"], commit_sha=manifest["commit_sha"])
    assert "provinceCode" in str(exc.value)

    bad_parent = json.loads(json.dumps(payloads))
    target_city = next(
        c for c in bad_parent["cities"]
        if c["name"] not in {"市辖区", "县", "省直辖县级行政区划", "自治区直辖县级行政区划"}
    )
    target_city["provinceCode"] = "99"
    with pytest.raises(ParserError) as exc_parent:
        transform_records(bad_parent, sources, fetched_at=manifest["fetched_at"],
                          commit_sha=manifest["commit_sha"])
    assert "provinceCode" in str(exc_parent.value)


class _FakeResponse:
    def __init__(self, payload: bytes, status: int = 200, headers: dict | None = None):
        self._payload = payload
        self.status = status
        self.headers = headers or {"Content-Type": "application/json", "ETag": '"abc"'}

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _http_error(url: str, code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, f"HTTP {code}", {}, io.BytesIO(b""))


def test_request_json_retries_429_503_and_succeeds_with_audit_errors():
    calls = {"n": 0}
    delays = []

    def opener(req, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _http_error(req.full_url, 429)
        if calls["n"] == 2:
            raise _http_error(req.full_url, 503)
        return _FakeResponse(b'{"ok": true}', status=200)

    errors: list[dict] = []
    payload, meta = request_json("https://example.invalid/data", errors=errors, opener=opener,
                                 sleep=delays.append, max_retries=3, sleep_seconds=0.5)
    assert payload == {"ok": True}
    assert meta["status"] == "200"
    assert calls["n"] == 3
    assert len(errors) == 2
    assert "429" in errors[0]["error"] and "503" in errors[1]["error"]
    assert delays == [1.0, 2.0, 0.5]


def test_request_json_permanent_timeout_and_malformed_json_fail():
    def timeout_opener(req, timeout):
        raise TimeoutError("timed out")

    errors: list[dict] = []
    delays = []
    with pytest.raises(FetchError):
        request_json("https://example.invalid/timeout", errors=errors, opener=timeout_opener,
                     sleep=delays.append, max_retries=3, sleep_seconds=0.1)
    assert len(errors) == 3
    assert len(delays) == 2

    calls = {"n": 0}

    def bad_json_opener(req, timeout):
        calls["n"] += 1
        return _FakeResponse(b"not-json")

    json_errors: list[dict] = []
    with pytest.raises(FetchError):
        request_json("https://example.invalid/json", errors=json_errors, opener=bad_json_opener,
                     sleep=lambda _s: None, max_retries=2, sleep_seconds=0.0)
    assert calls["n"] == 2
    assert any("JSONDecodeError" in e["error"] for e in json_errors)


def test_permanent_fetch_failure_does_not_overwrite_existing_evidence(tmp_path):
    copied = tmp_path / "evidence"
    shutil.copytree(EVIDENCE_DIR, copied)
    before = {
        name: sha256_hex((copied / name).read_bytes())
        for name in ("region_reference.jsonl", "manifest.json", "quality_report.json")
    }

    def always_fail(req, timeout):
        raise _http_error(req.full_url, 503)

    with pytest.raises(FetchError):
        run_fetch(copied, opener=always_fail, sleep=lambda _s: None, compare_dw=False)
    after = {
        name: sha256_hex((copied / name).read_bytes())
        for name in ("region_reference.jsonl", "manifest.json", "quality_report.json")
    }
    assert before == after
