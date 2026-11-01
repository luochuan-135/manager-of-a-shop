"""D2-1 + D2R2L：dev60 报告后处理 —— answer / default 空 SQL 清单（不改冻结的 `run_eval_C5.py`）。

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\d2_answer_empty_check.py --report eval/reports/<dev报告>.json
    .venv\\Scripts\\python.exe eval\\d2_answer_empty_check.py --report ... --tag d2r2l_dev

口径（写死，不外扩）：
- `answer`：`predicted_sql` 为空 或 未出现“执行SQL语句” ⇒ `answer_empty_sql`（fail，D2-1 起）。
- `default`：同条件 ⇒ `default_empty_sql`（fail，D2R2L 起）。`default` 是“带默认假设的 SQL
  回答态”，纯文本回答（无 SQL 无执行）不属于其正当形态；文本回答归 `no_data`/`non_sql`。
- `clarify/no_data/non_sql`：文本回答是正确形态，不受影响。
- `default_no_sql` 字段保留为 `default_empty_sql` 的旧名别名（`d2_metrics_report.py` 仍读它）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

EXEC_STAGE = "执行SQL语句"
ANSWER_EMPTY = "answer_empty_sql"
DEFAULT_EMPTY = "default_empty_sql"


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _turns_of(case: dict[str, Any]) -> list[dict[str, Any]]:
    """取轮次；无 turns 的老报告按单轮补齐（只读，不改变报告）。"""
    turns = case.get("turns")
    if turns:
        return list(turns)
    return [{
        "turn_index": 1,
        "expected_behavior": case.get("expected_behavior"),
        "behavior": case.get("final_behavior"),
        "sql": case.get("final_predicted_sql"),
        "executed_sql": case.get("executed_sql"),
        "stage_order": [],
    }]


def _executed(turn: dict[str, Any]) -> bool:
    if turn.get("executed_sql"):
        return True
    return EXEC_STAGE in (turn.get("stage_order") or [])


def analyze(report: dict[str, Any]) -> dict[str, Any]:
    cases = report.get("cases") or []
    answer_turns = 0
    answer_empty_items: list[dict[str, Any]] = []
    default_turns = 0
    default_empty_items: list[dict[str, Any]] = []
    other_expected_turns = 0

    for case in cases:
        case_id = str(case.get("id") or "")
        for position, turn in enumerate(_turns_of(case), start=1):
            expected = str(turn.get("expected_behavior") or "").strip()
            sql = str(turn.get("sql") or "").strip()
            executed = _executed(turn)
            if expected == "answer":
                answer_turns += 1
                if not sql or not executed:
                    detail = []
                    if not sql:
                        detail.append("SQL 为空")
                    if not executed:
                        detail.append("未执行")
                    answer_empty_items.append({
                        "case_id": case_id,
                        "turn_index": turn.get("turn_index") or position,
                        "expected_behavior": expected,
                        "behavior": turn.get("behavior"),
                        "sql_empty": not bool(sql),
                        "executed_sql": executed,
                        "failure_type": ANSWER_EMPTY,
                        "reason": "behavior=answer 且" + "、".join(detail),
                    })
            elif expected == "default":
                default_turns += 1
                if not sql or not executed:
                    detail = []
                    if not sql:
                        detail.append("SQL 为空")
                    if not executed:
                        detail.append("未执行")
                    default_empty_items.append({
                        "case_id": case_id,
                        "turn_index": turn.get("turn_index") or position,
                        "expected_behavior": expected,
                        "behavior": turn.get("behavior"),
                        "sql_empty": not bool(sql),
                        "executed_sql": executed,
                        "default_assumption": turn.get("default_assumption"),
                        "message": turn.get("message"),
                        "failure_type": DEFAULT_EMPTY,
                        "reason": "behavior=default 且" + "、".join(detail)
                                  + "（default 必须是 SQL 回答态）",
                    })
            elif expected:
                other_expected_turns += 1

    ratio = round(len(answer_empty_items) / answer_turns, 4) if answer_turns else None
    default_ratio = round(len(default_empty_items) / default_turns, 4) if default_turns else None
    return {
        "turns_total": sum(len(_turns_of(case)) for case in cases),
        "answer_turns": answer_turns,
        "answer_empty_sql": len(answer_empty_items),
        "answer_empty_ratio": ratio,
        "default_turns": default_turns,
        "default_empty_sql": len(default_empty_items),
        "default_empty_ratio": default_ratio,
        # 旧名别名（D2-1 起 d2_metrics_report.py 读它；D2R2L 归一到 default_empty_sql）
        "default_no_sql": len(default_empty_items),
        "other_expected_turns": other_expected_turns,
        "answer_empty_items": answer_empty_items,
        "default_empty_items": default_empty_items,
        "default_no_sql_items": default_empty_items,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="dev60 报告 answer/default 空 SQL 后处理（只读报告）")
    parser.add_argument("--report", required=True, help="dev60 报告 JSON 路径")
    parser.add_argument("--out-dir", default="eval/reports")
    parser.add_argument("--tag", default="d2_after_exec_choke_dev")
    parser.add_argument("--out-prefix", default="d2r2l_default_empty",
                        help="输出文件名前缀（D2R2L 起默认 d2r2l_default_empty）")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    report_path = _resolve_path(args.report)
    if not report_path.exists():
        print(f"[FAIL] 报告不存在: {report_path}", file=sys.stderr)
        return 2
    report = json.loads(report_path.read_text(encoding="utf-8"))
    stats = analyze(report)
    meta = report.get("meta") or {}

    finished_at = datetime.now()
    stamp = finished_at.strftime("%Y%m%d_%H%M%S")
    out_dir = _resolve_path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{args.out_prefix}_{args.tag}_{stamp}.json"

    payload = {
        "meta": {
            "tag": args.tag,
            "generated_at": finished_at.strftime("%Y-%m-%d %H:%M:%S"),
            "report": str(report_path),
            "report_tag": meta.get("tag"),
            "report_split": meta.get("split"),
            "holdout_run": meta.get("holdout_run"),
            "criteria": (
                "answer：behavior=answer 且（SQL 为空 或 未执行）⇒ answer_empty_sql；"
                "default：behavior=default 且（SQL 为空 或 未执行）⇒ default_empty_sql，"
                "default 必须是 SQL 回答态；"
                "clarify/no_data/non_sql 的文本回答不受影响"
            ),
        },
        "counts": {
            "turns_total": stats["turns_total"],
            "answer_turns": stats["answer_turns"],
            "answer_empty_sql": stats["answer_empty_sql"],
            "answer_empty_ratio": stats["answer_empty_ratio"],
            "default_turns": stats["default_turns"],
            "default_empty_sql": stats["default_empty_sql"],
            "default_empty_ratio": stats["default_empty_ratio"],
            "default_no_sql": stats["default_no_sql"],
            "other_expected_turns": stats["other_expected_turns"],
        },
        "answer_empty_items": stats["answer_empty_items"],
        "default_empty_items": stats["default_empty_items"],
        "default_no_sql_items": stats["default_no_sql_items"],
        "not_modified_runner": True,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                        encoding="utf-8")

    print(f"[D2R2L default-empty] report={report_path}")
    print(f"  轮次总数 {stats['turns_total']}；answer 轮 {stats['answer_turns']}；"
          f"answer_empty_sql {stats['answer_empty_sql']}（占比 {stats['answer_empty_ratio']}）；"
          f"default 轮 {stats['default_turns']}；"
          f"default_empty_sql {stats['default_empty_sql']}"
          f"（占比 {stats['default_empty_ratio']}）")
    for label, items in (("answer_empty_sql（不计入 default）", stats["answer_empty_items"]),
                         ("default_empty_sql", stats["default_empty_items"])):
        if items:
            ids = sorted({f"{item['case_id']}#{item['turn_index']}" for item in items})
            print(f"  {label}: {', '.join(ids)}")
    print(f"  输出: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
