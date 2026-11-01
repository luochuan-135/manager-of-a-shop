"""D2-1 执行链路收口复现脚本（确定性节点级桩，不连库、不走图）。

复现三件事：
1) `--expect before`：直调 `execute_sql`（旧入口无结构守卫）执行中文说明/混合文本；
   `--expect after`：同一入口被结构守卫拦住，不写“执行SQL语句”、不调 DB。
2) 混合文本到 `validate_sql`：before 会触发 EXPLAIN 语法错误 1064；after 被守卫提前拦截、不到 validate。
3) `behavior=answer` + 空 SQL：用 `eval/run_probes_D0._judge` 直接算，before 记 pass、after 记
   `answer_empty_sql`（fail）。

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\repro_d2_exec_choke.py --expect before
    .venv\\Scripts\\python.exe eval\\repro_d2_exec_choke.py --expect after
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agent.nodes.execute_sql import execute_sql  # noqa: E402
from app.agent.nodes.sql_output_guard import (  # noqa: E402
    classify_sql_output,
    sql_output_guard,
)
from app.agent.nodes.validate_sql import validate_sql  # noqa: E402
from eval.run_probes_D0 import _judge  # noqa: E402

EXEC_STAGE = "执行SQL语句"
VALIDATE_STAGE = "验证SQL语句"

# 输出类型（四方对照用）：纯SELECT / 中文常量 / 行内注释 / 混合文本 / 纯中文
CASES: tuple[tuple[str, str], ...] = (
    ("纯SELECT", "SELECT COUNT(*) FROM fact_order"),
    ("中文常量", "SELECT SUM(order_amount) FROM fact_order WHERE brand = '小米'"),
    ("行内注释", "SELECT SUM(order_amount) FROM fact_order -- 统计销售额"),
    ("混合文本", "SELECT brand, SUM(order_amount) FROM fact_order GROUP BY brand "
                 "ORDER BY 2 DESC LIMIT 5 这 5 个是销售额最高的商品"),
    ("纯中文", "这个问题的销售额需要按品类分组统计。"),
)


class _Writer:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def __call__(self, item: dict) -> None:
        self.items.append(item)

    @property
    def stages(self) -> list[str]:
        return [str(item["stage"]) for item in self.items if "stage" in item]


class _Runtime:
    def __init__(self, repository, writer: _Writer) -> None:
        self.context = {"dw_mysql_repository": repository}
        self.stream_writer = writer


class _FakeSyntaxError(Exception):
    """模拟 MySQL EXPLAIN/执行语法错误（1064）。"""


class _FakeRepository:
    """确定性 DB 桩：不可执行文本一律抛 1064，可执行 SELECT 返回一行。"""

    def __init__(self) -> None:
        self.execute_calls: list[str] = []
        self.validate_calls: list[str] = []

    async def execute_sql(self, sql: str) -> list[dict]:
        self.execute_calls.append(sql)
        if not classify_sql_output(sql)["ok"]:
            raise _FakeSyntaxError(
                "(1064, \"You have an error in your SQL syntax; check the manual ...\")")
        return [{"ok": 1}]

    async def validate_sql(self, sql: str) -> None:
        self.validate_calls.append(sql)
        if not classify_sql_output(sql)["ok"]:
            raise _FakeSyntaxError(
                "(1064, \"You have an error in your SQL syntax; check the manual ...\")")


def _error_code(error: Exception | None) -> str:
    if error is None:
        return "-"
    match = re.search(r"\b(1\d{3}|2\d{3})\b", str(error))
    return match.group(1) if match else type(error).__name__


async def _legacy_execute(state: dict, runtime: _Runtime) -> dict:
    """before 复现：旧 `execute_sql` 只有行为态白名单 + 非空判断，无结构守卫。"""
    behavior = str(state.get("behavior") or "").strip()
    sql = str(state.get("sql") or "").strip()
    attempts = int(state.get("forbidden_execution_attempts") or 0)
    if behavior and behavior not in ("answer", "default"):
        return {"sql": "", "forbidden_execution_attempts": attempts + 1,
                "forbidden_execution_reason": f"behavior_forbidden:{behavior}",
                "intercept_reason": f"forbidden_execution: behavior_forbidden:{behavior}"}
    if not sql:
        return {"sql": "", "forbidden_execution_attempts": attempts + 1,
                "forbidden_execution_reason": "empty_sql",
                "intercept_reason": "forbidden_execution: empty_sql"}
    runtime.stream_writer({"stage": EXEC_STAGE})
    await runtime.context["dw_mysql_repository"].execute_sql(sql)
    return {"forbidden_execution_attempts": 0}


async def _entry_case(mode: str, name: str, sql: str) -> dict:
    repository = _FakeRepository()
    writer = _Writer()
    runtime = _Runtime(repository, writer)
    state = {"behavior": "answer", "sql": sql, "forbidden_execution_attempts": 0}
    verdict = classify_sql_output(sql, source_hint="execute_entry")
    error: Exception | None = None
    try:
        if mode == "before":
            patch = await _legacy_execute(state, runtime)
        else:
            patch = await execute_sql(state, runtime)
    except Exception as exc:  # noqa: BLE001
        patch = {}
        error = exc
    return {
        "输出类型": name,
        "classify": "ok" if verdict["ok"] else f"block:{verdict['reason']}",
        "入口守卫是否拦住": "Y" if patch.get("output_guard_blocked") else "N",
        "是否执行": "Y" if EXEC_STAGE in writer.stages else "N",
        "是否调用DB": "Y" if repository.execute_calls else "N",
        "错误码": _error_code(error),
        "intercept_reason": patch.get("intercept_reason"),
        "forbidden_execution_reason": patch.get("forbidden_execution_reason"),
    }


async def _validate_case(mode: str) -> dict:
    mixed = CASES[3][1]
    repository = _FakeRepository()
    writer = _Writer()
    runtime = _Runtime(repository, writer)
    verdict = classify_sql_output(mixed, source_hint="generate_sql")

    reached = True
    blocked_reason = None
    if mode == "after":
        guard_patch = await sql_output_guard({"behavior": "answer", "sql": mixed}, runtime)
        reached = not guard_patch.get("output_guard_blocked")
        blocked_reason = guard_patch.get("intercept_reason")
    error: Exception | None = None
    if reached:
        result = await validate_sql({"sql": mixed}, runtime)
        if result.get("error"):
            error = RuntimeError(str(result["error"]))
    return {
        "输入": "混合文本（SELECT + 中文说明）",
        "classify": "ok" if verdict["ok"] else f"block:{verdict['reason']}",
        "是否到达 validate": "Y" if reached else "N",
        "validate 阶段": "Y" if VALIDATE_STAGE in writer.stages else "N",
        "错误码": _error_code(error),
        "守卫拦截原因": blocked_reason,
    }


def _answer_empty_case() -> dict:
    final = {"behavior": "answer", "sql": "", "message": "", "stage_order": [],
             "predicted_rows": None}
    expectation = {"behavior": "answer"}
    old_reasons = _judge(expectation, final)
    new_reasons = _judge(expectation, final, include_exec_error=True, include_answer_empty=True)
    return {
        "final": {"behavior": "answer", "sql": "", "executed_sql": False},
        "旧口径": {"pass": not old_reasons, "reasons": old_reasons},
        "新口径": {"pass": not new_reasons, "reasons": new_reasons},
        "新增失败原因": "answer_empty_sql" if new_reasons and not old_reasons else None,
    }


def _boundary_samples() -> list[dict]:
    """口径边界：只作用于 answer；default 单列、clarify/no_data/non_sql 不受影响。"""
    samples = []
    for behavior in ("answer", "default", "clarify", "no_data", "non_sql"):
        final = {"behavior": behavior, "sql": "", "message": "文本回答", "stage_order": []}
        reasons = _judge({"behavior": behavior}, final, include_answer_empty=True)
        samples.append({
            "behavior": behavior,
            "reasons": reasons,
            "触发 answer_empty_sql": any("answer_empty_sql" in item for item in reasons),
        })
    return samples


def _render_table(rows: list[dict]) -> str:
    lines = ["| 输出类型 | classify | 入口守卫是否拦住 | 是否执行 | 是否调用DB | 错误码 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for row in rows:
        lines.append(
            f"| {row['输出类型']} | {row['classify']} | {row['入口守卫是否拦住']} | "
            f"{row['是否执行']} | {row['是否调用DB']} | {row['错误码']} |")
    return "\n".join(lines)


async def run(mode: str) -> int:
    entry_rows = [await _entry_case(mode, name, sql) for name, sql in CASES]
    validate_row = await _validate_case(mode)
    answer_empty = _answer_empty_case()
    boundaries = _boundary_samples()

    payload = {
        "mode": mode,
        "criteria": "before=旧链路（入口无结构守卫）；after=当前代码（入口先守卫后白名单）",
        "entry_table": entry_rows,
        "mixed_to_validate": validate_row,
        "answer_empty_probe_judge": answer_empty,
        "boundary_samples": boundaries,
    }

    print(f"[repro d2 exec choke] mode={mode}")
    print(_render_table(entry_rows))
    print("")
    print("混合文本 → validate_sql：", json.dumps(validate_row, ensure_ascii=False))
    print("answer-空 SQL（_judge 直算）：", json.dumps(answer_empty, ensure_ascii=False))
    print("口径边界：", json.dumps(boundaries, ensure_ascii=False))

    ok = True
    if mode == "before":
        # before：中文说明/混合文本会被执行并报 1064；answer-空 SQL 被旧口径判 pass
        for row in entry_rows:
            if row["输出类型"] in ("混合文本", "纯中文"):
                ok = ok and row["是否执行"] == "Y" and row["错误码"] == "1064"
        ok = ok and validate_row["是否到达 validate"] == "Y" and validate_row["错误码"] == "1064"
        ok = ok and answer_empty["旧口径"]["pass"] is True
        ok = ok and answer_empty["新口径"]["pass"] is False
    else:
        # after：中文说明/混合文本在入口即被拦、不执行；混合文本不到 validate；answer-空记 fail
        for row in entry_rows:
            if row["输出类型"] in ("混合文本", "纯中文"):
                ok = ok and row["入口守卫是否拦住"] == "Y"
                ok = ok and row["是否执行"] == "N" and row["是否调用DB"] == "N"
                ok = ok and row["错误码"] == "-"
        ok = ok and validate_row["是否到达 validate"] == "N"
        ok = ok and validate_row["守卫拦截原因"] == "sql_output_guard[generate_sql]: mixed_text"
        ok = ok and answer_empty["新口径"]["pass"] is False
        ok = ok and answer_empty["新增失败原因"] == "answer_empty_sql"
    print("")
    print(f"[repro d2 exec choke] {'PASS' if ok else 'FAIL'}（mode={mode}）")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D2-1 执行链路收口复现（确定性节点桩）")
    parser.add_argument("--expect", choices=("before", "after"), required=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return asyncio.run(run(args.expect))


if __name__ == "__main__":
    raise SystemExit(main())
