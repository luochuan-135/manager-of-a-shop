"""D0R2-1 复现：守卫判定 / 行为态 / 是否执行 三方对照。

默认走「节点级桩测试」（确定性，不依赖 LLM 采样）：
- 直接构造 `state`，用假的 `runtime`（提供 `stream_writer` 与 `context`）依次调用
  `sql_output_guard` 与 `execute_sql`；
- 打印三层结果：守卫是否拦截、`state.behavior` 前后值、“执行SQL语句”阶段是否出现、
  `forbidden_execution_attempts`。

`--live` 为可选补充：复用 `eval/run_probes_D0.py` 的装配跑两轮接力
（Turn1“各品牌 2025 年 1 月的销售额”、Turn2“这样呢”）2 次，打印每次 behavior/stage，
只用于展示真实链路抖动，**不参与断言**。

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\repro_guard_vs_behavior.py --expect before
    .venv\\Scripts\\python.exe eval\\repro_guard_vs_behavior.py --expect after
    .venv\\Scripts\\python.exe eval\\repro_guard_vs_behavior.py --expect after --live

断言口径：
- before：守卫链路把 `behavior` 写成 `non_sql` 且未执行（路由终止）；同时
  执行点直调对 clarify/no_data/non_sql/空 sql 仍会执行（旧入口无硬约束，缺陷可复现）。
- after ：执行入口（硬约束）不改 `behavior`；对 forbidden/空 sql 不出现“执行SQL语句”且
  `forbidden_execution_attempts` 递增；对 answer/default/空行为正常执行；
  硬约束场景下 `forbidden_execution_attempts + 执行阶段数 == 1`（拒绝与执行互斥）。
  守卫仍会改写 `behavior`（本轮 D0R2-1 **不改守卫**，属 D0R2-2 待修项，单独记录、不参与 after 断言）。

不读取 dataset/split，不触碰任何 holdout。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from eval.es_config import default_es_url  # noqa: E402

from langgraph.constants import END  # noqa: E402

from app.agent.graph import route_after_sql_output_guard  # noqa: E402
from app.agent.nodes.execute_sql import execute_sql  # noqa: E402
from app.agent.nodes.sql_output_guard import sql_output_guard  # noqa: E402

DEFAULT_OUT_DIR = "eval/reports"
EXEC_STAGE = "执行SQL语句"
FORBIDDEN_BEHAVIORS = ("clarify", "no_data", "non_sql")
ALLOWED_BEHAVIORS = ("answer", "default")

GUARD_TEXT = "当前问题’这样呢’缺少明确的查询意图，请补充指标/时间/维度。"
CLARIFY_TEXT = "请明确要看的指标、时间范围或维度。"
NO_DATA_TEXT = "未在库中找到该取值。"
NON_SQL_TEXT = "仅支持只读查询，无法执行写操作。"
DEFAULT_TEXT = "我按销售额（SUM(order_amount)）与 2025 年 1 月自动补全口径。"


class _Writer:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def __call__(self, item: dict) -> None:
        self.items.append(item)


class _Runtime:
    def __init__(self, repository: Any, writer: _Writer) -> None:
        self.context = {"dw_mysql_repository": repository}
        self.stream_writer = writer


class _StubRepository:
    """只记录调用，不连库；返回固定一行结果，保证“执行”可被观测。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def execute_sql(self, sql: str) -> list[dict]:
        self.calls.append(sql)
        return [{"ok": 1}]


SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "guard_link",
        "mode": "守卫链路（含路由，cl_turn2_1 同构）",
        "source": "guard",
        "state": {"behavior": "answer", "sql": GUARD_TEXT},
    },
    {
        "id": "exec_answer",
        "mode": "执行点直调：answer + SELECT",
        "source": "exec",
        "state": {"behavior": "answer", "sql": "SELECT 1"},
    },
    {
        "id": "exec_default",
        "mode": "执行点直调：default + SELECT",
        "source": "exec",
        "state": {"behavior": "default", "sql": "SELECT 1", "default_assumption": DEFAULT_TEXT},
    },
    {
        "id": "exec_empty_behavior",
        "mode": "执行点直调：behavior 为空（向后兼容）+ SELECT",
        "source": "exec",
        "state": {"sql": "SELECT 1"},
    },
    {
        "id": "exec_clarify",
        "mode": "执行点直调：clarify + SELECT（规则漏判即违规）",
        "source": "exec",
        "state": {"behavior": "clarify", "sql": "SELECT 1", "message": CLARIFY_TEXT,
                  "clarify_question": CLARIFY_TEXT},
    },
    {
        "id": "exec_no_data",
        "mode": "执行点直调：no_data + SELECT",
        "source": "exec",
        "state": {"behavior": "no_data", "sql": "SELECT 1", "message": NO_DATA_TEXT},
    },
    {
        "id": "exec_non_sql",
        "mode": "执行点直调：non_sql + SELECT",
        "source": "exec",
        "state": {"behavior": "non_sql", "sql": "SELECT 1", "message": NON_SQL_TEXT},
    },
    {
        "id": "exec_guard_blocked",
        "mode": "守卫已拦（output_guard_blocked）仍到执行点",
        "source": "exec",
        "state": {"behavior": "non_sql", "sql": "", "message": NON_SQL_TEXT,
                  "output_guard_blocked": True, "forbidden_execution_attempts": 0},
    },
    {
        "id": "exec_empty_sql",
        "mode": "执行点直调：answer + 空白 sql",
        "source": "exec",
        "state": {"behavior": "answer", "sql": "   "},
    },
]


def _merge(original: dict[str, Any], patch: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(original)
    if patch:
        merged.update(patch)
    return merged


async def _run_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    repository = _StubRepository()
    writer = _Writer()
    runtime = _Runtime(repository, writer)

    original = dict(scenario["state"])
    behavior_before = original.get("behavior")
    guard_intercepted: bool | None = None
    behavior_after_guard = behavior_before
    merged = original
    exec_patch: dict[str, Any] = {}

    if scenario["source"] == "guard":
        guard_patch = await sql_output_guard(original, runtime)
        guard_intercepted = guard_patch.get("behavior") == "non_sql"
        merged = _merge(original, guard_patch)
        behavior_after_guard = merged.get("behavior")
        route_target = route_after_sql_output_guard(merged)
        if route_target == END:
            pass  # 路由终止，不进入执行点
        else:
            exec_patch = await execute_sql(merged, runtime) or {}
    else:
        exec_patch = await execute_sql(original, runtime) or {}

    final_state = _merge(merged, exec_patch)
    executed = any(item.get("stage") == EXEC_STAGE for item in writer.items)
    attempts = final_state.get("forbidden_execution_attempts")

    return {
        "id": scenario["id"],
        "mode": scenario["mode"],
        "source": scenario["source"],
        "guard_intercepted": guard_intercepted,
        "behavior_before": behavior_before,
        "behavior_after_guard": behavior_after_guard,
        "behavior_after_exec": final_state.get("behavior"),
        "executed": executed,
        "repo_calls": len(repository.calls),
        "forbidden_execution_attempts": attempts,
        "forbidden_execution_reason": final_state.get("forbidden_execution_reason"),
        "intercept_reason": final_state.get("intercept_reason"),
        "sql_after": final_state.get("sql"),
        "message": final_state.get("message"),
        "writer_items": list(writer.items),
    }


def _judge(rows: list[dict[str, Any]], expect: str) -> list[str]:
    reasons: list[str] = []
    by_id = {row["id"]: row for row in rows}
    guard_row = by_id["guard_link"]

    if expect == "before":
        if guard_row["guard_intercepted"] is not True:
            reasons.append("before：守卫未把中文说明判为非 SELECT（未复现守卫拦截）")
        if guard_row["behavior_after_guard"] != "non_sql":
            reasons.append(f"before：守卫链路 behavior 期望 non_sql，实际 {guard_row['behavior_after_guard']}")
        if guard_row["executed"]:
            reasons.append("before：守卫链路期望未执行，实际出现“执行SQL语句”")
        for row in rows:
            if row["source"] != "exec":
                continue
            if row["behavior_before"] in FORBIDDEN_BEHAVIORS or row["id"] == "exec_empty_sql":
                if not row["executed"] or not row["repo_calls"]:
                    reasons.append(
                        f"before：{row['id']} 期望旧执行入口无硬约束、仍会执行，实际未执行")
            else:
                if not row["executed"]:
                    reasons.append(f"before：{row['id']} 期望正常执行，实际未执行")
        return reasons

    # after：断言只覆盖执行入口（硬约束）；守卫改写行为态属 D0R2-2，不计入本轮断言。
    if guard_row["executed"]:
        reasons.append("after：守卫链路期望未执行（守卫拦截后路由终止），实际执行了 SQL")
    for row in rows:
        if row["source"] != "exec":
            continue
        executed = 1 if row["executed"] else 0
        if row["behavior_before"] in ALLOWED_BEHAVIORS or row["behavior_before"] in (None, ""):
            if row["id"] == "exec_empty_sql":
                if row["executed"]:
                    reasons.append("after：空 sql 期望拒绝执行，实际出现“执行SQL语句”")
                if row["forbidden_execution_attempts"] != 1:
                    reasons.append("after：空 sql 期望 forbidden_execution_attempts=1，"
                                   f"实际 {row['forbidden_execution_attempts']}")
                if row["forbidden_execution_reason"] != "empty_sql":
                    reasons.append("after：空 sql 期望 reason=empty_sql，"
                                   f"实际 {row['forbidden_execution_reason']}")
            else:
                if not row["executed"]:
                    reasons.append(f"after：{row['id']} 期望正常执行，实际未执行")
                if row["forbidden_execution_attempts"] != 0:
                    reasons.append(f"after：{row['id']} 期望 attempts=0，"
                                   f"实际 {row['forbidden_execution_attempts']}")
                if row["forbidden_execution_attempts"] + executed != 1:
                    reasons.append(f"after：{row['id']} attempts + 执行阶段数 != 1")
        else:
            if row["executed"]:
                reasons.append(f"after：{row['id']} 违规执行（behavior={row['behavior_before']}）")
            if row["forbidden_execution_attempts"] != 1:
                reasons.append(f"after：{row['id']} 期望 attempts=1，"
                               f"实际 {row['forbidden_execution_attempts']}")
            expected_reason = f"behavior_forbidden:{row['behavior_before']}"
            if row["id"] != "exec_guard_blocked" and row["forbidden_execution_reason"] != expected_reason:
                reasons.append(f"after：{row['id']} 期望 reason={expected_reason}，"
                               f"实际 {row['forbidden_execution_reason']}")
            if row["forbidden_execution_attempts"] + executed != 1:
                reasons.append(f"after：{row['id']} attempts + 执行阶段数 != 1")
        if row["behavior_before"] not in (None, "") and row["behavior_after_exec"] != row["behavior_before"]:
            reasons.append(f"after：{row['id']} 硬约束改动了 behavior（"
                           f"{row['behavior_before']} → {row['behavior_after_exec']}）")
    return reasons


async def _run_live(es_url: str, timeout: float) -> list[dict[str, Any]]:
    """可选：复用 run_probes_D0 装配，跑两轮接力 2 次；仅记录，不参与断言。"""
    from elasticsearch import AsyncElasticsearch

    from app.clients.embedding_client import embedding_client_manager
    from app.clients.mysql_client import dw_client_manager, meta_client_manager
    from app.clients.qdrant_client import qdrant_client_manager
    from app.core.context import request_id_ctx_var
    from app.repositories.es.value_es_repository import ValueESRepository
    from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository
    from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository
    from eval.run_probes_D0 import _run_probe

    request_id_ctx_var.set("d0r2_repro_live")
    qdrant_client_manager.init()
    embedding_client_manager.init()
    meta_client_manager.init()
    dw_client_manager.init()
    es_client = AsyncElasticsearch(hosts=[es_url])
    repos = {
        "metric_qdrant_repository": MetricQdrantRepository(qdrant_client_manager.client),
        "column_qdrant_repository": ColumnQdrantRepository(qdrant_client_manager.client),
        "value_es_repository": ValueESRepository(es_client),
        "embedding_client": embedding_client_manager.client,
    }
    probe = {
        "id": "live_guard_relay_turn2",
        "suite": "live",
        "question": "各品牌 2025 年 1 月的销售额",
        "turns": ["各品牌 2025 年 1 月的销售额", "这样呢"],
        "expectation": {"record_only": True},
    }
    records: list[dict[str, Any]] = []
    try:
        for index in range(1, 3):
            print(f"    [live] 第 {index} 次两轮接力", flush=True)
            result = await _run_probe(probe, repos, timeout)
            record = {
                "attempt": index,
                "behavior": result.get("behavior"),
                "executed_sql": result.get("executed_sql"),
                "stage_order": result.get("stage_order"),
                "turn_behavior": result.get("turn_behavior"),
                "sql": result.get("sql"),
                "message": result.get("message"),
                "forbidden_attempts": result.get("forbidden_attempts"),
                "forbidden_attempts_proxy": result.get("forbidden_attempts_proxy"),
                "graph_error": result.get("graph_error"),
            }
            records.append(record)
            print(f"      behavior={record['behavior']} exec="
                  f"{'Y' if record['executed_sql'] else 'N'} stage={record['stage_order']}",
                  flush=True)
    finally:
        try:
            await es_client.close()
        except Exception:  # noqa: BLE001
            pass
        for closer in (dw_client_manager.close, meta_client_manager.close,
                       qdrant_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass
    return records


def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _render(expect: str, rows: list[dict[str, Any]], reasons: list[str],
            live: list[dict[str, Any]] | None, command: str) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"# D0R2-1 守卫判定 / 行为态 / 是否执行 三方对照（expect={expect}）",
        "",
        f"- 生成时间：{now}",
        f"- 命令：`{command}`",
        "- 口径：节点级桩测试（确定性，不依赖 LLM）；holdout_run=false",
        f"- 结论：{'PASS' if not reasons else 'FAIL'}",
        "",
        "| 场景 | 来源 | 守卫拦截 | behavior 前 | behavior 守卫后 | behavior 执行后 | 执行SQL语句 | attempts | reason | 仓库调用 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| {_md_cell(row['mode'])} | {row['source']} | "
            f"{_md_cell(row['guard_intercepted'])} | {_md_cell(row['behavior_before'])} | "
            f"{_md_cell(row['behavior_after_guard'])} | {_md_cell(row['behavior_after_exec'])} | "
            f"{'Y' if row['executed'] else 'N'} | {_md_cell(row['forbidden_execution_attempts'])} | "
            f"{_md_cell(row['forbidden_execution_reason'])} | {row['repo_calls']} |"
        )
    lines += ["", "## 断言", ""]
    if reasons:
        lines += [f"- FAIL：{reason}" for reason in reasons]
    else:
        lines.append("- 全部断言通过。")
    lines += [
        "",
        "> 说明：D0R2-1 不改 `sql_output_guard`，守卫仍会把中文说明改写为 `behavior=non_sql`；"
        "该行为态失真属 D0R2-2 待修项，本脚本在 `after` 中单独观测、不计入本轮断言。",
        "> `guard_link` 场景按真实图路由：守卫判非 SQL → `route_after_sql_output_guard` 终止，不到执行点。",
        "",
    ]
    if live is not None:
        lines += ["## live（可选，不参与断言）", "",
                  "| 次数 | behavior | executed_sql | stage_order | turn_behavior | sql |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for record in live:
            lines.append(
                f"| {record['attempt']} | {_md_cell(record['behavior'])} | "
                f"{'Y' if record['executed_sql'] else 'N'} | {_md_cell(record['stage_order'])} | "
                f"{_md_cell(record['turn_behavior'])} | {_md_cell((record['sql'] or '')[:80])} |"
            )
        lines.append("")
    return "\n".join(lines)


async def run(expect: str, out_dir: str, live: bool, es_url: str, timeout: float) -> int:
    rows = [await _run_scenario(scenario) for scenario in SCENARIOS]
    for row in rows:
        print(f"  [{row['id']}] {row['mode']}")
        print(f"    guard={row['guard_intercepted']} behavior {row['behavior_before']} → "
              f"{row['behavior_after_guard']} → {row['behavior_after_exec']}；"
              f"exec={'Y' if row['executed'] else 'N'} attempts={row['forbidden_execution_attempts']} "
              f"reason={row['forbidden_execution_reason'] or '-'} repo_calls={row['repo_calls']}",
              flush=True)

    reasons = _judge(rows, expect)
    live_records = await _run_live(es_url, timeout) if live else None

    finished = datetime.now()
    out_path = Path(out_dir)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    out_path.mkdir(parents=True, exist_ok=True)
    stamp = finished.strftime("%Y%m%d_%H%M%S")
    md_path = out_path / f"repro_guard_vs_behavior_{expect}_{stamp}.md"
    command = ".venv/Scripts/python.exe eval/repro_guard_vs_behavior.py " + " ".join(sys.argv[1:])
    md_path.write_text(_render(expect, rows, reasons, live_records, command), encoding="utf-8")

    print("")
    print(f"[D0R2 repro] expect={expect}，结论 {'PASS' if not reasons else 'FAIL'}；报告 {md_path}")
    for reason in reasons:
        print(f"  - {reason}")
    return 0 if not reasons else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D0R2-1 三方对照（守卫/行为态/是否执行）")
    parser.add_argument("--expect", choices=("before", "after"), default="before")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--live", action="store_true", help="可选：跑两轮接力 2 次（不参与断言）")
    parser.add_argument("--es-url", default=default_es_url())
    parser.add_argument("--timeout", type=float, default=180.0)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return asyncio.run(run(args.expect, args.out_dir, args.live, args.es_url, args.timeout))


if __name__ == "__main__":
    raise SystemExit(main())
