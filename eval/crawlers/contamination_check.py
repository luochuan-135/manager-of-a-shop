"""L14 污染/泄漏检测：候选爬虫数据 vs 既有评测集（C5 dev/holdout、MT dev）。

方法：纯标准库 SimHash64 + token Jaccard 双重判定；命中记录写入 quarantine 并从可发布集合剔除。
安全约束：报告/日志不复制被比对评测数据（尤其 holdout）的原文，仅记录脱敏的引用哈希与计数。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_HAMMING_THRESHOLD = 3
DEFAULT_JACCARD_THRESHOLD = 0.85
CANDIDATE_FIELDS = ("canonical_name", "short_name", "aliases", "code",
                    "level", "parent_code", "province_name")


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").lower()).strip()


def _tokens(text: str) -> frozenset[str]:
    normalized = _clean_text(text)
    if not normalized:
        return frozenset()
    compact = re.sub(r"\s+", "", normalized)
    tokens = set(re.findall(r"[a-z0-9_]{2,}", normalized))
    tokens.update(re.findall(r"[\u4e00-\u9fff]", compact))
    for n in (2, 3):
        if len(compact) >= n:
            tokens.update(compact[i:i + n] for i in range(len(compact) - n + 1))
    return frozenset(tokens)


def _hash64(token: str) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest(), "big")


def simhash64(tokens: Iterable[str]) -> int:
    vector = [0] * 64
    for token in tokens:
        hashed = _hash64(token)
        for bit in range(64):
            vector[bit] += 1 if (hashed >> bit) & 1 else -1
    result = 0
    for bit, value in enumerate(vector):
        if value > 0:
            result |= 1 << bit
    return result


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def candidate_document(record: Mapping[str, Any]) -> str:
    if any(key in record for key in CANDIDATE_FIELDS):
        payload = {key: record.get(key) for key in CANDIDATE_FIELDS}
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if "question" in record or "turns" in record:
        return eval_documents(record)
    return json.dumps(dict(record), ensure_ascii=False, sort_keys=True)


def eval_documents(record: Mapping[str, Any]) -> str:
    parts: list[str] = []
    question = record.get("question")
    if isinstance(question, str) and question.strip():
        parts.append(question)
    for turn in record.get("turns") or []:
        if isinstance(turn, Mapping):
            user = turn.get("user") or turn.get("query")
            if isinstance(user, str) and user.strip():
                parts.append(user)
    if not parts:
        parts.append(json.dumps(record, ensure_ascii=False, sort_keys=True))
    return "\n".join(parts)


def _load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _default_datasets() -> list[dict]:
    return [
        {
            "name": "c5",
            "path": PROJECT_ROOT / "eval" / "dataset" / "nl2sql_C5.jsonl",
            "split_file": PROJECT_ROOT / "eval" / "split_C5_dev_holdout.json",
        },
        {
            "name": "mt_dev",
            "path": PROJECT_ROOT / "eval" / "dataset" / "nl2sql_mt_dev.jsonl",
        },
    ]


def _load_eval_entries(datasets: Iterable[Mapping[str, Any]]) -> list[dict]:
    entries: list[dict] = []
    for ds in datasets:
        name = str(ds["name"])
        path = Path(ds["path"])
        records = _load_jsonl(path)
        split_groups = None
        split_file = ds.get("split_file")
        if split_file and Path(split_file).exists():
            split = json.loads(Path(split_file).read_text(encoding="utf-8"))
            dev_ids = {str(x) for x in (split.get("dev") or [])}
            holdout_ids = {str(x) for x in (split.get("holdout") or [])}
            split_groups = (dev_ids, holdout_ids)
        for index, record in enumerate(records):
            group = name
            if split_groups is not None:
                rec_id = str(record.get("id") or "")
                dev_ids, holdout_ids = split_groups
                if rec_id in dev_ids:
                    group = f"{name}_dev"
                elif rec_id in holdout_ids:
                    group = f"{name}_holdout"
                else:
                    group = f"{name}_other"
            text = eval_documents(record)
            tokens = _tokens(text)
            entries.append({
                "group": group,
                "ref_hash": hashlib.sha256(f"{group}:{index}:{record.get('id', '')}".encode()).hexdigest()[:16],
                "simhash": simhash64(tokens),
                "tokens": tokens,
            })
    return entries


def check_contamination(candidate_records: list[dict], *,
                        datasets: Iterable[Mapping[str, Any]] | None = None,
                        hamming_threshold: int = DEFAULT_HAMMING_THRESHOLD,
                        jaccard_threshold: float = DEFAULT_JACCARD_THRESHOLD) -> dict[str, Any]:
    """返回污染报告与 clean/quarantine 记录（纯函数，不写文件）。"""
    ds_list = list(datasets) if datasets is not None else _default_datasets()
    eval_entries = _load_eval_entries(ds_list)
    group_counts: Counter = Counter(entry["group"] for entry in eval_entries)
    group_hits: Counter = Counter()

    clean: list[dict] = []
    hits: list[dict] = []
    quarantine: list[dict] = []
    for index, record in enumerate(candidate_records):
        doc = candidate_document(record)
        tokens = _tokens(doc)
        signature = simhash64(tokens)
        matched = None
        for entry in eval_entries:
            distance = hamming_distance(signature, entry["simhash"])
            if distance > hamming_threshold:
                continue
            overlap = jaccard(tokens, entry["tokens"])
            if overlap >= jaccard_threshold:
                matched = {
                    "matched_group": entry["group"],
                    "matched_ref_hash": entry["ref_hash"],
                    "hamming_distance": distance,
                    "jaccard": round(overlap, 4),
                }
                break
        if matched is None:
            clean.append(record)
            continue
        candidate_key = f"{record.get('level', '')}:{record.get('code') or record.get('canonical_name')}"
        hit = {
            "candidate_index": index,
            "candidate_key": candidate_key,
            "candidate_sha256_12": hashlib.sha256(doc.encode("utf-8")).hexdigest()[:12],
            **matched,
        }
        hits.append(hit)
        group_hits[matched["matched_group"]] += 1
        quarantine.append({
            **record,
            "_quarantine": hit,
        })

    groups = sorted(group_counts)
    dataset_reports = [
        {"group": group, "records": group_counts[group], "hits": group_hits.get(group, 0)}
        for group in groups
    ]
    return {
        "method": "simhash64+token_jaccard",
        "thresholds": {"hamming_distance": hamming_threshold, "jaccard": jaccard_threshold},
        "candidate_count": len(candidate_records),
        "datasets": dataset_reports,
        "total_hits": len(hits),
        "hits": hits,
        "holdout_content_logged": False,
        "clean_count": len(clean),
        "clean_records": clean,
        "quarantine_records": quarantine,
    }


def write_contamination_evidence(result: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    """把报告与 quarantine 落盘；报告不包含任何评测数据原文。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {k: v for k, v in result.items()
              if k not in ("clean_records", "quarantine_records")}
    report["quarantine_file"] = "quarantine.jsonl"
    report["quarantine_written"] = len(result["quarantine_records"])
    report_path = out_dir / "contamination_report.json"
    quarantine_path = out_dir / "quarantine.jsonl"
    with quarantine_path.open("w", encoding="utf-8", newline="\n") as f:
        for record in result["quarantine_records"]:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    report["quarantine_sha256"] = hashlib.sha256(quarantine_path.read_bytes()).hexdigest()
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def run_contamination_check(candidate_path: Path, out_dir: Path, *,
                            datasets: Iterable[Mapping[str, Any]] | None = None,
                            hamming_threshold: int = DEFAULT_HAMMING_THRESHOLD,
                            jaccard_threshold: float = DEFAULT_JACCARD_THRESHOLD) -> dict[str, Any]:
    candidates = _load_jsonl(Path(candidate_path))
    result = check_contamination(
        candidates, datasets=datasets,
        hamming_threshold=hamming_threshold, jaccard_threshold=jaccard_threshold)
    report = write_contamination_evidence(result, Path(out_dir))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="候选爬虫数据污染/泄漏检测（SimHash64 + Jaccard）")
    parser.add_argument("--candidate", default=str(
        PROJECT_ROOT / "eval" / "crawlers" / "evidence" / "region_reference" / "region_reference.jsonl"))
    parser.add_argument("--out-dir", default=str(
        PROJECT_ROOT / "eval" / "crawlers" / "evidence" / "region_reference"))
    parser.add_argument("--hamming", type=int, default=DEFAULT_HAMMING_THRESHOLD)
    parser.add_argument("--jaccard", type=float, default=DEFAULT_JACCARD_THRESHOLD)
    args = parser.parse_args(argv)
    report = run_contamination_check(
        Path(args.candidate), Path(args.out_dir),
        hamming_threshold=args.hamming, jaccard_threshold=args.jaccard)
    print(f"candidates={report['candidate_count']} hits={report['total_hits']} clean={report['clean_count']}")
    print(f"datasets={json.dumps(report['datasets'], ensure_ascii=False)}")
    print(f"report={Path(args.out_dir) / 'contamination_report.json'}")
    return 1 if report["total_hits"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
