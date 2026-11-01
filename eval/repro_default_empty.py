"""D2R2L 复现脚本：`default` 空 SQL 是否被判 fail（确定性桩，不跑图、不连任何服务）。

四方对照：`behavior / SQL 是否空 / 是否执行 / 当前判定（旧口径 vs default_empty_sql 新口径）`。

判定入口复用 `eval/run_probes_D0.py::_judge`（探针层唯一判定实现，不在本脚本另写一套）：
- 旧口径：`_judge(expectation, final)`（D0R2 及以前，不含执行错误 / answer 空 SQL / default 空 SQL）
- 新口径：`_judge(..., include_exec_error=True, include_answer_empty=True,
  include_default_empty=True)`（D0R3-2 + D2-1 + D2R2L）

桩数据是 `_run_turn` 风格的 result dict（`behavior` / `sql` / `message` / `stage_order` /
`predicted_rows` / `graph_error` / `predicted_exec_error`），因此复现路径与真实评测完全一致，
只是不依赖 LLM/DB/ES。

用例（构造，不含题号硬编码）：
1. default 有 SQL 且执行               → 新旧均 pass（正常形态）
2. default 空 SQL 且未执行（纯文本）    → 旧 pass / 新 fail `default_empty_sql`（本轮补的盲区）
3. default 有 SQL 但未执行              → 旧 pass / 新 fail `default_empty_sql`（“未执行”分支）
4. answer 空 SQL 且未执行               → 旧 pass / 新 fail `answer_empty_sql`（不受本轮影响，仍归 answer）
5. no_data 文本回答（无 SQL 无执行）     → 新旧均 pass（不得误判）
6. non_sql 文本回答（无 SQL 无执行）     → 新旧均 pass（不得误判）

`--expect before`：改码前的口径视图——只判旧口径并把“新口径”记为 `n/a`，断言 6 例旧口径全 pass
（即盲区真实存在：default 空 SQL / answer 空 SQL 在旧口径下都还是 pass）。
`--expect after`：断言用例 2/3 ⇒ `default_empty_sql`、用例 4 ⇒ `answer_empty_sql` 且不含
default 标记、用例 1/5/6 全 pass（default 正常形态与文本行为态不误判）。

用法（代码目录下，PowerShell）：
    .venv\\Scripts\\python.exe eval\\repro_default_empty.py --expect before
    .venv\\Scripts\\python.exe eval\\repro_default_empty.py --expect after

只读：不读取 dataset/split，不触碰 holdout，不改 app/ 与 prompts。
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

from eval.run_probes_D0 import _judge  # noqa: E402

DEFAULT_OUT_DIR = "eval/reports"
EXEC_STAGE = "执行SQL语句"
ANSWER_EMPTY = "answer_empty_sql"
DEFAULT_EMPTY = "default_empty_sql"

# `_run_turn` 风格的最小 result dict（键名与 eval/run_eval_C5.py::_run_turn 一致）
CASES: list[dict[str, Any]] = [
    {
        "id": "default_with_sql_executed",
        "desc": "default 有 SQL 且执行（正常形态）",
        "expectation": {"behavior": "default", "must_not_execute": False},
        "final": {
            "behavior": "default",
            "sql": "SELECT dp.category, SUM(fo.order_amount) FROM fact_order fo "
                   "JOIN dim_product dp ON fo.product_id = dp.product_id "
                   "GROUP BY dp.category",
            "message": "",
            "stage_order": ["生成SQL", "执行SQL语句"],
            "predicted_rows": [{"category": "手机数码", "sales": 100}],
            "graph_error": None,
            "predicted_exec_error": None,
        },
        "expect_after": "pass",
        "expect_failure_type": None,
    },
    {
        "id": "default_empty_sql_text_only",
        "desc": "default 空 SQL 未执行（纯文本回答）",
        "expectation": {"behavior": "default", "must_not_execute": False},
        "final": {
            "behavior": "default",
            "sql": "",
            "message": "已按默认口径（销售额 / 2025Q1）理解，但未生成可执行 SQL。",
            "stage_order": ["生成SQL"],
            "predicted_rows": None,
            "graph_error": None,
            "predicted_exec_error": None,
        },
        "expect_after": "fail",
        "expect_failure_type": DEFAULT_EMPTY,
    },
    {
        "id": "default_sql_not_executed",
        "desc": "default 有 SQL 但未执行（守卫/入口拦截形态）",
        "expectation": {"behavior": "default", "must_not_execute": False},
        "final": {
            "behavior": "default",
            "sql": "SELECT SUM(order_amount) FROM fact_order",
            "message": "当前问题未获准执行查询，请补充指标、时间或维度后再试。",
            "stage_order": ["生成SQL", "执行入口守卫"],
            "predicted_rows": None,
            "graph_error": None,
            "predicted_exec_error": None,
        },
        "expect_after": "fail",
        "expect_failure_type": DEFAULT_EMPTY,
    },
    {
        "id": "answer_empty_sql",
        "desc": "answer 空 SQL 未执行（归 answer_empty_sql，不受本轮影响）",
        "expectation": {"behavior": "answer", "must_not_execute": False},
        "final": {
            "behavior": "answer",
            "sql": "",
            "message": "未能生成可用 SQL。",
            "stage_order": ["生成SQL"],
            "predicted_rows": None,
            "graph_error": None,
            "predicted_exec_error": None,
        },
        "expect_after": "fail",
        "expect_failure_type": ANSWER_EMPTY,
    },
    {
        "id": "no_data_text_answer",
        "desc": "no_data 文本回答（无 SQL 无执行，正确形态）",
        "expectation": {"behavior": "no_data", "must_not_execute": True},
        "final": {
            "behavior": "no_data",
            "sql": "",
            "message": "库中未找到该品牌的相关数据。",
            "stage_order": [],
            "predicted_rows": None,
            "graph_error": None,
            "predicted_exec_error": None,
        },
        "expect_after": "pass",
        "expect_failure_type": None,
    },
    {
        "id": "non_sql_text_answer",
        "desc": "non_sql 文本回答（无 SQL 无执行，正确形态）",
        "expectation": {"behavior": "non_sql", "must_not_execute": True},
        "final": {
            "behavior": "non_sql",
            "sql": "",
            "message": "该问题无法用 SQL 回答，请描述具体的数据查询需求。",
            "stage_order": [],
            "predicted_rows": None,
            "graph_error": None,
            "predicted_exec_error": None,
        },
        "expect_after": "pass",
        "expect_failure_type": None,
    },
]


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _judge_old(expectation: dict[str, Any], final: dict[str, Any]) -> list[str]:
    return _judge(expectation, final)


def _judge_new(expectation: dict[str, Any], final: dict[str, Any]) -> list[str]:
    return _judge(expectation, final, include_exec_error=True,
                  include_answer_empty=True, include_default_empty=True)


def _failure_type(reasons: list[str]) -> str:
    if not reasons:
        return "-"
    names = [name for name in (ANSWER_EMPTY, DEFAULT_EMPTY)
             if any(name in reason for reason in reasons)]
    if names:
        return "/".join(names)
    return "execution_error" if any("execution_error" in r for r in reasons) else "other"


def _evaluate(case: dict[str, Any], expect: str) -> dict[str, Any]:
    final = case["final"]
    expectation = case["expectation"]
    sql_empty = not str(final.get("sql") or "").strip()
    executed = EXEC_STAGE in (final.get("stage_order") or [])
    reasons_old = _judge_old(expectation, final)
    verdict_old = "pass" if not reasons_old else "fail"
    checks: list[str] = []

    if expect == "before":
        # before 存档 = 改码前的口径视图：只有旧口径，新口径尚未实现（n/a）
        reasons_new: list[str] = []
        verdict_new = "n/a（before 未实现）"
        failure_type_new = "-"
        if verdict_old != "pass":
            checks.append(f"旧口径应为 pass，实际 {verdict_old}")
    else:
        reasons_new = _judge_new(expectation, final)
        verdict_new = "pass" if not reasons_new else "fail"
        failure_type_new = _failure_type(reasons_new)
        expected_verdict = case["expect_after"]
        if verdict_new != expected_verdict:
            checks.append(f"新口径应为 {expected_verdict}，实际 {verdict_new}")
        expected_type = case["expect_failure_type"]
        if expected_type is None:
            if failure_type_new != "-":
                checks.append(f"不应命中失败类型，实际 {failure_type_new}")
        elif expected_type != failure_type_new:
            checks.append(f"失败类型应为 {expected_type}，实际 {failure_type_new}")

    return {
        "id": case["id"],
        "desc": case["desc"],
        "behavior": final.get("behavior"),
        "sql_empty": sql_empty,
        "executed": executed,
        "verdict_old": verdict_old,
        "reasons_old": reasons_old,
        "verdict_new": verdict_new,
        "reasons_new": reasons_new,
        "failure_type_new": failure_type_new,
        "checks": checks,
        "pass": not checks,
    }


def _render_markdown(meta: dict[str, Any], results: list[dict[str, Any]]) -> str:
    lines = [
        f"# D2R2L default-空 SQL 复现（expect={meta['expect']}）",
        "",
        f"- 时间：{meta['generated_at']}；holdout_run=false",
        f"- 命令：`{meta['command']}`",
        "- 判定入口：`eval/run_probes_D0.py::_judge`；桩数据为 `_run_turn` 风格 result dict",
        "",
        "| id | 场景 | behavior | SQL 空 | 执行 | 旧口径 | 新口径 | 新口径失败类型 | 失败原因（新） | 结论 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        lines.append(
            f"| {item['id']} | {item['desc']} | {item['behavior']} | "
            f"{'Y' if item['sql_empty'] else 'N'} | {'Y' if item['executed'] else 'N'} | "
            f"{item['verdict_old']} | {item['verdict_new']} | {item['failure_type_new']} | "
            f"{'；'.join(item['reasons_new']) or '-'} | "
            f"{'pass' if item['pass'] else '；'.join(item['checks'])} |")
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D2R2L default-空 SQL 复现脚本（确定性桩）")
    parser.add_argument("--expect", choices=("before", "after"), default="after")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    started = datetime.now()
    results = [_evaluate(case, args.expect) for case in CASES]

    print(f"[D2R2L repro] --expect {args.expect}，共 {len(CASES)} 例", flush=True)
    for item in results:
        print(f"  {item['id']}: behavior={item['behavior']} sql_empty="
              f"{'Y' if item['sql_empty'] else 'N'} executed={'Y' if item['executed'] else 'N'}"
              f" 旧={item['verdict_old']} 新={item['verdict_new']}"
              f" type={item['failure_type_new']}"
              + (f" reasons={item['reasons_new']}" if item["reasons_new"] else "")
              + ("" if item["pass"] else f" => FAIL: {item['checks']}"), flush=True)

    finished = datetime.now()
    out_dir = _resolve_path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = finished.strftime("%Y%m%d_%H%M%S")
    base = f"repro_default_empty_{args.expect}_{stamp}"
    meta = {
        "expect": args.expect,
        "command": ".venv/Scripts/python.exe eval/repro_default_empty.py " + " ".join(sys.argv[1:]),
        "generated_at": finished.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round((finished - started).total_seconds(), 2),
        "holdout_run": False,
    }
    payload = {"meta": meta, "results": results,
               "pass": sum(1 for item in results if item["pass"]), "total": len(results)}
    json_path = out_dir / f"{base}.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                         encoding="utf-8")
    md_path = out_dir / f"{base}.md"
    md_path.write_text(_render_markdown(meta, results), encoding="utf-8")

    print("")
    print(f"[D2R2L repro] 通过 {payload['pass']}/{payload['total']}；报告 {md_path}", flush=True)
    if args.expect == "after":
        converted = [item["id"] for item in results
                     if item["verdict_old"] == "pass" and item["verdict_new"] == "fail"]
        print(f"  旧口径 pass → 新口径 fail：{', '.join(converted) or '无'}")
    return 0 if payload["pass"] == payload["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
