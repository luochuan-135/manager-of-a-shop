"""T13 口径冲突 clarify dev 评测：先过 L14 污染检测，再跑 L16 冲突种子用例。

用法（项目根目录）：
    .venv\\Scripts\\python.exe eval\\run_conflict_clarify_dev.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agent.nodes.behavior_router import pre_route  # noqa: E402
from eval.crawlers.contamination_check import check_contamination  # noqa: E402

DEFAULT_DATASET = PROJECT_ROOT / "eval" / "dataset" / "conflict_clarify_dev.jsonl"
DEFAULT_OUT = PROJECT_ROOT / "eval" / "reports" / "conflict_clarify_dev_20261216.json"


def load_cases(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def build_report(cases: list[dict]) -> dict:
    contamination = check_contamination(cases)
    rows = []
    for case in cases:
        result = pre_route(case["question"], {}) or {}
        actual = result.get("behavior") or "llm_needed"
        row = {
            "id": case["id"],
            "question": case["question"],
            "expected_behavior": case["expected_behavior"],
            "actual_behavior": actual,
            "behavior_ok": actual == case["expected_behavior"],
            "expected_conflict_id": case.get("expected_conflict_id"),
            "actual_conflict_id": result.get("conflict_id"),
            "conflict_id_ok": (result.get("conflict_id") == case.get("expected_conflict_id")),
            "clarify_question": result.get("clarify_question"),
            "seed_from": case.get("seed_from"),
        }
        rows.append(row)
    clarify_rows = [r for r in rows if r["expected_behavior"] == "clarify"]
    control_rows = [r for r in rows if r["expected_behavior"] == "answer"]
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "stage": "T13-conflict-clarify-dev",
        "dataset": str(DEFAULT_DATASET.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "holdout_run": False,
        "contamination_gate": {
            "passed": contamination["total_hits"] == 0,
            "total_hits": contamination["total_hits"],
            "method": contamination["method"],
            "thresholds": contamination["thresholds"],
            "datasets": contamination["datasets"],
        },
        "summary": {
            "cases": len(rows),
            "behavior_ok": sum(1 for r in rows if r["behavior_ok"]),
            "behavior_rate": round(sum(1 for r in rows if r["behavior_ok"]) / len(rows), 4) if rows else None,
            "clarify_expected": len(clarify_rows),
            "clarify_hit": sum(1 for r in clarify_rows if r["actual_behavior"] == "clarify"),
            "clarify_recall": round(
                sum(1 for r in clarify_rows if r["actual_behavior"] == "clarify") / len(clarify_rows), 4)
            if clarify_rows else None,
            "conflict_id_ok": sum(1 for r in clarify_rows if r["conflict_id_ok"]),
            "control_expected": len(control_rows),
            "over_clarify_count": sum(1 for r in control_rows if r["actual_behavior"] == "clarify"),
            "ea_evaluated": 0,
            "ea_note": "clarify/answer 行为种子集不执行 SQL，EA 不在本集合评估（由 C5 dev60 回归承担）",
        },
        "cases": rows,
    }


def render_md(report: dict) -> str:
    s = report["summary"]
    lines = [
        "# T13 口径冲突 clarify dev 报告",
        "",
        f"- 数据集：`{report['dataset']}`；L14 污染门禁：{report['contamination_gate']['passed']}"
        f"（hits={report['contamination_gate']['total_hits']}）；holdout_run=false",
        f"- 行为：{s['behavior_ok']}/{s['cases']}={s['behavior_rate']}；clarify 召回："
        f"{s['clarify_hit']}/{s['clarify_expected']}={s['clarify_recall']}；"
        f"control 过澄清：{s['over_clarify_count']}/{s['control_expected']}",
        "",
        "| 题号 | 问题 | 期望 | 实际 | 冲突 ID | 行为OK |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in report["cases"]:
        lines.append(
            f"| {r['id']} | {r['question']} | {r['expected_behavior']} | {r['actual_behavior']} | "
            f"{r['actual_conflict_id']} | {r['behavior_ok']} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T13 conflict clarify dev 评测")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    cases = load_cases(Path(args.dataset))
    report = build_report(cases)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    out.with_suffix(".md").write_text(render_md(report), encoding="utf-8")
    s = report["summary"]
    print(f"cases={s['cases']} behavior={s['behavior_ok']}/{s['cases']} "
          f"clarify_recall={s['clarify_hit']}/{s['clarify_expected']} "
          f"over_clarify={s['over_clarify_count']} contamination_hits={report['contamination_gate']['total_hits']}")
    print(f"report={out}")
    ok = (report["contamination_gate"]["passed"] and s["behavior_ok"] == s["cases"]
          and s["over_clarify_count"] == 0 and s["conflict_id_ok"] == s["clarify_expected"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
