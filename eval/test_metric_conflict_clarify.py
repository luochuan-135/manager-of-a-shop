"""T13: 口径冲突种子、语义 clarify 与 dev 污染门禁测试（离线）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent.metric_conflicts import (  # noqa: E402
    detect_metric_conflict_clarify,
    load_metric_conflicts,
)
from app.agent.nodes.behavior_router import pre_route  # noqa: E402
from eval.crawlers.contamination_check import check_contamination  # noqa: E402
from eval.run_conflict_clarify_dev import build_report, load_cases  # noqa: E402

CONFLICT_DATASET = ROOT / "eval" / "dataset" / "conflict_clarify_dev.jsonl"
L16_CONFLICTS = ROOT / "eval" / "crawlers" / "evidence" / "external_metric_evidence" / "conflicts.json"


def test_conflict_seed_consistent_with_l16_conflicts():
    seed = {c["id"]: c for c in load_metric_conflicts()}
    l16 = {c["id"]: c for c in json.loads(L16_CONFLICTS.read_text(encoding="utf-8"))["conflicts"]}
    assert set(seed) == set(l16) == {"CONFLICT-001", "CONFLICT-002", "CONFLICT-003"}
    for conflict_id, item in seed.items():
        assert item["severity"] == l16[conflict_id]["severity"]
        assert item["internal_metric"] == l16[conflict_id]["internal_metric"]
        assert item["clarify_terms"] and item["clarify_question"]


def test_pre_route_clarifies_conflict_questions_and_keeps_controls_answer():
    cases = load_cases(CONFLICT_DATASET)
    assert len(cases) >= 6
    for case in cases:
        result = pre_route(case["question"], {}) or {}
        assert result.get("behavior") == case["expected_behavior"], (case["id"], result)
        if case["expected_behavior"] == "clarify":
            assert result.get("conflict_id") == case["expected_conflict_id"], (case["id"], result)
            assert result.get("message") and result.get("clarify_question")
        else:
            assert result.get("conflict_id") is None


def test_conflict_detector_specificity_and_normal_queries():
    assert detect_metric_conflict_clarify("2025 年收入是多少？")["conflict_id"] == "CONFLICT-001"
    assert detect_metric_conflict_clarify("2025 年退款金额和退款率是多少？")["conflict_id"] == "CONFLICT-002"
    assert detect_metric_conflict_clarify("软删除订单的销售额")["conflict_id"] == "CONFLICT-003"
    assert detect_metric_conflict_clarify("2025 年 1 月各品牌销售额是多少？") is None
    assert detect_metric_conflict_clarify("2025 年订单笔数是多少？") is None


def test_conflict_dev_cases_pass_contamination_gate_and_report():
    cases = load_cases(CONFLICT_DATASET)
    contamination = check_contamination(cases)
    assert contamination["total_hits"] == 0
    assert contamination["candidate_count"] == len(cases)
    assert any(d["group"] == "c5_holdout" for d in contamination["datasets"])
    report = build_report(cases)
    assert report["contamination_gate"]["passed"] is True
    assert report["summary"]["behavior_ok"] == len(cases)
    assert report["summary"]["over_clarify_count"] == 0
    assert report["summary"]["clarify_hit"] == report["summary"]["clarify_expected"]
    assert report["summary"]["conflict_id_ok"] == report["summary"]["clarify_expected"]
