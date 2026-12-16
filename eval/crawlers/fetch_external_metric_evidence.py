"""L16 外部指标口径证据采集（T11 12 个内部指标的外部对齐 + 冲突清单 + 复核记录）。

数据源：GitHub 公开仓库 brunolnetto/deh-dbt-mastery（MIT），经公开 REST Contents API 读取
`ecommerce/models/semantic/semantic_orders.yml` 与 `semantic_products.yml`，固定 commit，
保存 raw 快照与 sha256；仅提取指标定义/度量/表达式，不复制代码实现。

说明：外部公开站点（Wikipedia/Investopedia 等）在本环境不可达/403；不可对齐的内部指标
明确标记 blocked 及原因，不编造来源或摘录。人工复核记录初始状态为 pending_human_review。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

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

REPO = "brunolnetto/deh-dbt-mastery"
LICENSE = "MIT"
BRANCH = "main"
API = "https://api.github.com"
WEB = f"https://github.com/{REPO}"
PARSER_VERSION = "external-metric-evidence-1.0.0"
OUT_DIR = Path(__file__).resolve().parent / "evidence" / "external_metric_evidence"
INTERNAL_CONFIG = PROJECT_ROOT / "conf" / "meta_config.yaml"
SOURCE_FILES = [
    ("ecommerce/models/semantic/semantic_orders.yml", "semantic_orders"),
    ("ecommerce/models/semantic/semantic_products.yml", "semantic_products"),
]

ALIGNMENTS: dict[str, dict[str, Any]] = {
    "GMV": {
        "external": ["gross_merchandise_value"],
        "status": "aligned",
        "notes": "外部定义：Sum of gross order value across all orders（sum of amount）；内部：SUM(fact_order.order_amount) 不扣退款。公式一致。",
    },
    "AOV": {
        "external": ["average_order_value"],
        "status": "aligned",
        "notes": "外部：average_order_value = gross_merchandise_value / orders；内部：SUM(order_amount) / COUNT(DISTINCT order_id)，等价。",
    },
    "销售额": {
        "external": ["revenue", "gross_merchandise_value"],
        "status": "conflict",
        "notes": "外部 revenue 仅统计已支付订单（paid orders），而内部销售额=SUM(order_amount) 全量订单金额，等同外部 GMV；同名指标映射存在口径歧义。",
    },
    "订单笔数": {
        "external": ["orders", "order_count"],
        "status": "aligned",
        "notes": "外部：Total number of orders（measure order_count = count_distinct(order_id)）；内部：COUNT(DISTINCT order_id)。",
    },
    "销量": {
        "external": ["items_sold"],
        "status": "aligned",
        "notes": "外部：Total units sold across order items（semantic_products 的 total_units_sold）；内部：SUM(fact_order.order_quantity)。",
    },
    "客户数": {
        "external": ["purchasers"],
        "status": "aligned",
        "notes": "外部：Total number of purchasing customers（measure purchaser_count = count_distinct(customer_id)）；内部：COUNT(DISTINCT customer_id)。",
    },
    "复购客户数": {
        "external": [],
        "status": "blocked",
        "blocked_reason": "公开 MIT 仓库只定义 purchasers/order_count，未定义复购/重复购买客户指标；无合规外部定义可引用。",
    },
    "每单平均件数": {
        "external": [],
        "status": "blocked",
        "blocked_reason": "外部仓库有 items_sold 与 orders 但未定义“每单平均件数”指标；不把推导公式冒充外部定义。",
    },
    "人均消费额": {
        "external": [],
        "status": "blocked",
        "blocked_reason": "外部仅有 average_order_value（每订单均值），无每客户消费额指标，口径不同不可替代。",
    },
    "最高单笔订单金额": {
        "external": [],
        "status": "blocked",
        "blocked_reason": "外部语义模型未定义 max order amount 指标。",
    },
    "最低单笔订单金额": {
        "external": [],
        "status": "blocked",
        "blocked_reason": "外部语义模型未定义 min order amount 指标。",
    },
    "会员消费金额": {
        "external": [],
        "status": "blocked",
        "blocked_reason": "外部仓库无会员等级维度/会员消费指标；无合规外部定义可引用。",
    },
}

CONFLICTS: list[dict[str, Any]] = [
    {
        "id": "CONFLICT-001",
        "internal_metric": "销售额",
        "external_metric": "revenue",
        "conflict_type": "revenue_vs_gmv_scope",
        "severity": "high",
        "description": "外部将 revenue 定义为已支付订单收入（Total recognized revenue from paid orders），而内部销售额定义为全量订单金额 SUM(order_amount)（与外部 GMV 同口径）；若按英文名 revenue 直译会产生口径歧义。",
        "owner": "数据产品组 / 财务口径负责人",
        "status": "open",
        "recommendation": "确认销售额业务口径：若为全量成交额统一映射 GMV；若为已支付收入则更名或增加支付状态过滤，并在语义表区分。",
    },
    {
        "id": "CONFLICT-002",
        "internal_metric": "GMV",
        "external_metric": "refunded_amount/refund_rate",
        "conflict_type": "refund_scope_gap",
        "severity": "medium",
        "description": "外部语义模型提供退款金额/退款率指标；内部 DW 无退款表/字段，内部 GMV 明确定义不扣退款。",
        "owner": "数据平台 / 数据产品组",
        "status": "open",
        "recommendation": "若业务需要退款净额口径，需扩展 DW 模型；当前对外话术不得宣称支持退款净额。",
    },
    {
        "id": "CONFLICT-003",
        "internal_metric": "GMV / 订单笔数",
        "external_metric": "gross_merchandise_value / orders",
        "conflict_type": "soft_delete_scope_diff",
        "severity": "low",
        "description": "外部 semantic_models 描述声明 soft-deleted orders 包含在模型内、查询时按 status/deleted_at 过滤；内部 DW 无软删除字段，默认包含全部事实行。",
        "owner": "数据产品组",
        "status": "open",
        "recommendation": "对齐外部定义时需补充 deleted_at/status 等价过滤的适用性说明。",
    },
]

FIELD_MAPPING = {
    "external_metric.name": "metrics[].name",
    "external_metric.description": "metrics[].description",
    "external_metric.aggregation": "type_params.measure -> semantic_models[].measures[] (agg/expr/description) 或 ratio numerator/denominator",
    "external_metric.source_file": "manifest.files[].path",
    "external_metric.source_url": "manifest.files[].html_url (pinned commit)",
    "external_metric.license": "source.license (MIT)",
    "alignment.internal": "conf/meta_config.yaml metrics[name].definition/aggregation/default_time_range",
}


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_semantic_yaml(text: str) -> tuple[dict[str, dict], dict[str, dict]]:
    """解析 dbt semantic yaml 的 measures 与 metrics（仅提取所需字段）。"""
    data = yaml.safe_load(text) or {}
    measures: dict[str, dict] = {}
    for semantic_model in data.get("semantic_models") or []:
        if not isinstance(semantic_model, dict):
            continue
        for measure in semantic_model.get("measures") or []:
            if isinstance(measure, dict) and measure.get("name"):
                measures[str(measure["name"])] = {
                    "name": str(measure["name"]),
                    "description": str(measure.get("description") or ""),
                    "agg": str(measure.get("agg") or ""),
                    "expr": str(measure.get("expr") or ""),
                }
    metrics: dict[str, dict] = {}
    for metric in data.get("metrics") or []:
        if not isinstance(metric, dict) or not metric.get("name"):
            continue
        name = str(metric["name"])
        type_params = metric.get("type_params") or {}
        measure_name = str(type_params.get("measure") or "") if isinstance(type_params, dict) else ""
        measure = measures.get(measure_name)
        definition_parts = [str(metric.get("description") or "")]
        aggregation = ""
        if measure_name:
            if measure:
                definition_parts.append(
                    f"measure={measure_name}: {measure['description']} (agg={measure['agg']}, expr={measure['expr']})")
                aggregation = f"{measure['agg']}({measure['expr']})"
            else:
                aggregation = f"measure={measure_name}"
        elif metric.get("type") == "ratio" and isinstance(type_params, dict):
            num = (type_params.get("numerator") or {}).get("name")
            den = (type_params.get("denominator") or {}).get("name")
            definition_parts.append(f"ratio: {num} / {den}")
            aggregation = f"{num} / {den}"
        metrics[name] = {
            "name": name,
            "description": str(metric.get("description") or ""),
            "definition": "；".join(p for p in definition_parts if p),
            "type": str(metric.get("type") or ""),
            "aggregation": aggregation,
            "raw_metric": metric,
            "related_measure": measure,
        }
    return measures, metrics


def load_internal_metrics(path: Path = INTERNAL_CONFIG) -> tuple[list[dict], str]:
    raw_bytes = Path(path).read_bytes()
    cfg = yaml.safe_load(raw_bytes.decode("utf-8")) or {}
    metrics = []
    for metric in cfg.get("metrics") or []:
        metrics.append({
            "name": str(metric.get("name")),
            "description": str(metric.get("description") or ""),
            "definition": str(metric.get("definition") or ""),
            "aggregation": str(metric.get("aggregation") or ""),
            "default_time_range": str(metric.get("default_time_range") or ""),
            "dimension_constraints": metric.get("dimension_constraints") or [],
            "synonyms": metric.get("synonyms") or [],
            "owner": str(metric.get("owner") or ""),
            "relevance": "internal",
        })
    return metrics, sha256_hex(raw_bytes)


def build_evidence(*, decoded: dict[str, str], files: list[dict], repo_info: dict[str, Any],
                   commit_sha: str, fetched_at: str, internal_metrics: list[dict],
                   internal_sha256: str, errors: list[dict]) -> tuple[dict, dict, dict]:
    """纯构建：解析 raw YAML → 外部指标目录 → 对齐/冲突/复核记录 + manifest。"""
    catalog: dict[str, dict] = {}
    parsed_measures: dict[str, dict] = {}
    for entry in files:
        key = str(entry["key"])
        text = decoded[key]
        measures, metrics = parse_semantic_yaml(text)
        parsed_measures[key] = measures
        for name, metric in metrics.items():
            catalog[name] = {
                **metric,
                "source_file": entry["path"],
                "source_url": entry["html_url"],
                "source_commit": commit_sha,
                "fetched_at": fetched_at,
                "license": LICENSE,
                "raw_file": entry["decoded_file"],
            }

    metric_entries: list[dict] = []
    review_records: list[dict] = []
    for internal in internal_metrics:
        spec = ALIGNMENTS.get(internal["name"])
        if spec is None:
            metric_entries.append({
                "metric_name": internal["name"], "internal": internal,
                "alignment_status": "blocked",
                "external_metrics": [],
                "blocked_reason": "未配置外部对齐规则（需人工补充）",
                "human_review": {"status": "pending_human_review", "reviewer": None, "reviewed_at": None},
            })
            continue
        expected = list(spec.get("external") or [])
        external_evidence = [catalog[name] for name in expected if name in catalog]
        missing = [name for name in expected if name not in catalog]
        status = spec["status"]
        blocked_reason = spec.get("blocked_reason")
        if expected and missing and not external_evidence:
            status = "blocked"
            blocked_reason = f"外部指标在快照中缺失: {missing}"
        entry = {
            "metric_name": internal["name"],
            "internal": internal,
            "alignment_status": status,
            "external_metrics": [
                {
                    "name": ext["name"],
                    "description": ext["description"],
                    "definition": ext["definition"],
                    "aggregation": ext["aggregation"],
                    "type": ext["type"],
                    "source_file": ext["source_file"],
                    "source_url": ext["source_url"],
                    "source_commit": ext["source_commit"],
                    "fetched_at": ext["fetched_at"],
                    "license": ext["license"],
                    "raw_file": ext["raw_file"],
                    "raw_excerpt": {
                        "metric": ext["raw_metric"],
                        "related_measure": ext["related_measure"],
                    },
                }
                for ext in external_evidence
            ],
            "alignment_notes": spec.get("notes") or "",
            "blocked_reason": blocked_reason,
            "human_review": {
                "status": "pending_human_review",
                "reviewer": None,
                "reviewed_at": None,
                "notes": "自动对齐草稿；需对应指标 owner 人工确认口径与冲突处理结论",
            },
        }
        metric_entries.append(entry)
        review_records.append({
            "metric_name": internal["name"],
            "alignment_status": status,
            "human_review_status": "pending_human_review",
            "reviewer": None,
            "reviewed_at": None,
        })

    aligned = sum(1 for e in metric_entries if e["alignment_status"] == "aligned")
    conflicts = sum(1 for e in metric_entries if e["alignment_status"] == "conflict")
    blocked = sum(1 for e in metric_entries if e["alignment_status"] == "blocked")
    evidence = {
        "schema_version": 1,
        "evidence_type": "external_metric_evidence",
        "generated_at": fetched_at,
        "parser_version": PARSER_VERSION,
        "external_source": {
            "name": REPO,
            "repo_url": WEB,
            "license": LICENSE,
            "commit_sha": commit_sha,
            "repo": repo_info,
            "files": files,
            "compliance": {
                "public_data_only": True,
                "login_or_captcha_bypass": False,
                "request_interval_seconds": DEFAULT_SLEEP_SECONDS,
                "max_retries": DEFAULT_MAX_RETRIES,
                "user_agent": DEFAULT_USER_AGENT,
                "attribution": "external metric definitions excerpted from MIT-licensed repository; license text at repo URL",
            },
            "exceptions": errors,
        },
        "internal_source": {
            "path": "conf/meta_config.yaml",
            "sha256": internal_sha256,
            "metric_count": len(internal_metrics),
        },
        "field_mapping": FIELD_MAPPING,
        "summary": {
            "internal_metrics": len(internal_metrics),
            "aligned": aligned,
            "conflict": conflicts,
            "blocked": blocked,
            "unmatched_internal_metrics": [],
            "human_review_status": "pending_human_review",
            "human_reviewed_count": 0,
            "human_review_pending_count": len(review_records),
        },
        "metrics": metric_entries,
        "human_review_records": review_records,
        "human_review_summary": {
            "status": "pending_human_review",
            "reviewer": None,
            "reviewed_at": None,
            "required_reviewer": "数据产品组指标 owner",
            "note": "本文件为自动对齐草稿，人工复核尚未完成；不得宣称已完成人工签署。",
        },
    }
    conflicts_doc = {
        "schema_version": 1,
        "generated_at": fetched_at,
        "external_source_commit": commit_sha,
        "license": LICENSE,
        "count": len(CONFLICTS),
        "conflicts": CONFLICTS,
        "human_review_summary": evidence["human_review_summary"],
    }
    manifest = {
        "manifest_version": 1,
        "evidence_type": "external_metric_evidence",
        "parser_version": PARSER_VERSION,
        "generated_at": fetched_at,
        "fetched_at": fetched_at,
        "commit_sha": commit_sha,
        "source": {
            "name": REPO,
            "repo_url": WEB,
            "license": LICENSE,
            "commit_sha": commit_sha,
            "repo": repo_info,
        },
        "files": files,
        "field_mapping": FIELD_MAPPING,
        "compliance": evidence["external_source"]["compliance"],
        "output": {
            "evidence_file": "external_metric_evidence.json",
            "conflicts_file": "conflicts.json",
            "internal_metric_count": len(internal_metrics),
            "aligned": aligned,
            "conflict": conflicts,
            "blocked": blocked,
        },
    }
    return evidence, conflicts_doc, manifest


def run_fetch(evidence_dir: Path = OUT_DIR, *, opener: Callable[..., Any] | None = None,
              sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    evidence_dir = Path(evidence_dir)
    raw_dir = evidence_dir / "raw"
    errors: list[dict] = []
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
    files: list[dict] = []
    decoded: dict[str, str] = {}
    raw_payloads: list[tuple[str, bytes, bytes, dict]] = []
    for rel_path, key in SOURCE_FILES:
        api_url = f"{API}/repos/{REPO}/contents/{rel_path}?ref={commit_sha}"
        payload, headers = request_json(api_url, errors=errors, opener=opener, sleep=sleep)
        if payload.get("type") != "file" or "content" not in payload:
            raise FetchError(f"unexpected contents API payload for {rel_path}")
        raw_bytes = base64.b64decode(payload["content"])
        decoded_text = raw_bytes.decode("utf-8")
        raw_api_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        files.append({
            "key": key,
            "path": rel_path,
            "api_url": api_url,
            "html_url": f"{WEB}/blob/{commit_sha}/{rel_path}",
            "blob_sha": payload.get("sha"),
            "size": payload.get("size"),
            "size_matches_decoded": bool(payload.get("size") == len(raw_bytes)),
            "decoded_sha256": sha256_hex(raw_bytes),
            "raw_api_sha256": sha256_hex(raw_api_bytes),
            "raw_api_file": f"raw/{key}_api.json",
            "decoded_file": f"raw/{key}.yml",
            "fetched_at": fetched_at,
            "headers": headers,
        })
        decoded[key] = decoded_text
        raw_payloads.append((f"raw/{key}_api.json", raw_api_bytes, f"raw/{key}.yml", raw_bytes))
    internal_metrics, internal_sha = load_internal_metrics()
    evidence, conflicts_doc, manifest = build_evidence(
        decoded=decoded, files=files, repo_info=repo_info, commit_sha=commit_sha,
        fetched_at=fetched_at, internal_metrics=internal_metrics,
        internal_sha256=internal_sha, errors=errors)

    evidence_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)
    for api_rel, api_bytes, decoded_rel, decoded_bytes in raw_payloads:
        (evidence_dir / api_rel).write_bytes(api_bytes)
        (evidence_dir / decoded_rel).write_bytes(decoded_bytes)
    evidence_path = evidence_dir / "external_metric_evidence.json"
    conflicts_path = evidence_dir / "conflicts.json"
    evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    conflicts_path.write_text(json.dumps(conflicts_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest["output"]["evidence_sha256"] = sha256_hex(evidence_path.read_bytes())
    manifest["output"]["conflicts_sha256"] = sha256_hex(conflicts_path.read_bytes())
    (evidence_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"evidence": evidence, "conflicts": conflicts_doc, "manifest": manifest,
            "manifest_path": evidence_dir / "manifest.json"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="采集外部公开指标口径证据并对齐 T11 语义表")
    parser.add_argument("--evidence-dir", default=str(OUT_DIR))
    args = parser.parse_args(argv)
    try:
        result = run_fetch(Path(args.evidence_dir))
    except FetchError as exc:
        print(f"[FAIL] FetchError: {exc}", file=sys.stderr)
        return 2
    summary = result["evidence"]["summary"]
    print(json.dumps(summary, ensure_ascii=False))
    print(f"conflicts={result['conflicts']['count']} manifest={result['manifest_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
