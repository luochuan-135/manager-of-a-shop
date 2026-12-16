"""D0R3-1 复现：`correct_sql` 输出是否经过 SQL 输出守卫（四方对照）。

四方对照 =「守卫是否覆盖 correct_sql / 输出类型 / 是否执行 / 错误码」。

默认走**确定性节点级**复现（不依赖 LLM 采样）：
- 直接构造 `state`（模拟 `correct_sql` 刚返回的结果），用 fake runtime（`stream_writer` +
  `context.dw_mysql_repository` 桩）依次跑「守卫 → 路由 → validate_sql → execute_sql」；
- 桩库只做一件事：对非 SELECT/WITH 文本抛 `1064`，用于复现“中文说明被当 SQL 执行”；
  该正则只服务于桩库模拟 MySQL，**不参与守卫判定**（守卫判定只有 `sql_output_guard` 一份实现）；
- 守卫是否覆盖 `correct_sql` 由**编译后图结构**判定（`correct_sql → correct_sql_guard` 是否连边），
  不靠脚本里的 if 分支。

`--live` 为可选补充：跑 2 次「毛利水平大概多少」（**该问句仅为复现样本，不构成规则**），
打印 stage 序列 / 是否执行 / graph_error，仅记录、不参与断言。

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\repro_correct_sql_guard.py --expect before
    .venv\\Scripts\\python.exe eval\\repro_correct_sql_guard.py --expect after
    .venv\\Scripts\\python.exe eval\\repro_correct_sql_guard.py --expect after --live

断言口径：
- before：守卫**不覆盖** correct_sql；中文说明经 correct_sql → validate_sql 触发 1064，
  attempts=2 时进一步进入 execute_sql 并再次 1064（`executed=true`）；正常 SELECT 不被拦。
- after ：守卫覆盖 correct_sql；中文说明被拦（`sql=""`、`output_guard_blocked=true`）且路由 END
  （不执行、无错误码）；正常 SELECT 放行且执行成功；`behavior` 不被守卫改写；
  generate_sql 路径守卫行为与 D0R2 一致（拦截/放行、`sql_output_guard[generate_sql]` 来源标注）。

不读取 dataset/split，不触碰任何 holdout。
"""

from __future__ import annotations

import argparse
import asyncio
import re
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

import app.agent.graph as graph_module  # noqa: E402
from app.agent.graph import (  # noqa: E402
    route_after_sql_output_guard,
    route_after_validate,
)
from app.agent.nodes.execute_sql import execute_sql  # noqa: E402
from app.agent.nodes.sql_output_guard import sql_output_guard  # noqa: E402
from app.agent.nodes.validate_sql import validate_sql  # noqa: E402

DEFAULT_OUT_DIR = "eval/reports"
EXEC_STAGE = "执行SQL语句"

# 仅用于桩库模拟 MySQL 语法错误（不参与守卫判定）
_DB_STUB_SELECT_RE = re.compile(r"(?is)^(?:select|with)\b")

CHINESE_TEXT = ("无法生成可执行的 SQL：当前可用数据表信息为空，且原始“待纠正的 SQL”并非 SQL 语句，"
                "请补充 fact_order 表的字段信息（尤其是毛利相关字段名）。")
SELECT_SQL = ("SELECT SUM(order_amount) AS 销售额 FROM fact_order "
              "WHERE date_id BETWEEN 20250101 AND 20250131")
MYSQL_1064 = ("ProgrammingError: (1064, \"You have an error in your SQL syntax; check the manual "
              "that corresponds to your MySQL server version\")")


class _Writer:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def __call__(self, item: dict) -> None:
        self.items.append(item)

    @property
    def stages(self) -> list[str]:
        return [str(item["stage"]) for item in self.items if "stage" in item]


class _Runtime:
    def __init__(self, repository: Any, writer: _Writer) -> None:
        self.context = {"dw_mysql_repository": repository}
        self.stream_writer = writer


class _StubRepository:
    """只记录调用；非 SELECT/WITH 文本按 MySQL 1064 抛错，复现“中文说明被当 SQL 执行”。"""

    def __init__(self) -> None:
        self.validate_calls: list[str] = []
        self.execute_calls: list[str] = []

    async def validate_sql(self, sql: str) -> None:
        self.validate_calls.append(sql)
        if not _DB_STUB_SELECT_RE.match((sql or "").strip()):
            raise RuntimeError(MYSQL_1064)

    async def execute_sql(self, sql: str) -> list[dict]:
        self.execute_calls.append(sql)
        if not _DB_STUB_SELECT_RE.match((sql or "").strip()):
            raise RuntimeError(MYSQL_1064)
        return [{"ok": 1}]


def _graph_structure() -> tuple[set[tuple[str, str]], set[str]]:
    drawable = graph_module.graph.get_graph()
    edges = {(str(edge.source), str(edge.target)) for edge in drawable.edges}
    nodes = {str(node) for node in drawable.nodes}
    return edges, nodes


def _guard_covers_correct_sql() -> bool:
    edges, nodes = _graph_structure()
    return "correct_sql_guard" in nodes and ("correct_sql", "correct_sql_guard") in edges


def _route_after_correct_guard(state: dict[str, Any]) -> str:
    """调用图里注册的同一个路由函数；未注册（before 态）时返回空串，由调用方判定。"""
    router = getattr(graph_module, "route_after_correct_guard", None)
    return router(state) if router else ""


SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "cs_correct_text_attempt1",
        "mode": "correct_sql 路径 + 中文说明（第 1 次纠错后，attempts=1）",
        "path": "correct_sql",
        "state": {"query": "毛利水平大概多少", "behavior": "default",
                  "sql": CHINESE_TEXT, "correction_attempts": 1, "error": MYSQL_1064},
    },
    {
        "id": "cs_correct_text_exhausted",
        "mode": "correct_sql 路径 + 中文说明（纠错用尽，attempts=2）",
        "path": "correct_sql",
        "state": {"query": "毛利水平大概多少", "behavior": "default",
                  "sql": CHINESE_TEXT, "correction_attempts": 2,
                  "error": MYSQL_1064},
    },
    {
        "id": "cs_correct_select",
        "mode": "correct_sql 路径 + 正常 SELECT（attempts=1）",
        "path": "correct_sql",
        "state": {"query": "各品类 2025 年 1 月销售额", "behavior": "answer",
                  "sql": SELECT_SQL, "correction_attempts": 1, "error": "Unknown column"},
    },
    {
        "id": "gs_text_regression",
        "mode": "generate_sql 路径 + 中文说明（D0R2 回归）",
        "path": "generate_sql",
        "state": {"query": "各品类卖得怎么样？", "behavior": "default",
                  "sql": CHINESE_TEXT, "correction_attempts": 0},
    },
    {
        "id": "gs_select_regression",
        "mode": "generate_sql 路径 + 正常 SELECT（D0R2 回归）",
        "path": "generate_sql",
        "state": {"query": "各品类 2025 年 1 月销售额", "behavior": "answer",
                  "sql": SELECT_SQL, "correction_attempts": 0},
    },
]


def _error_code(error: str | None) -> str:
    if not error:
        return "none"
    match = re.search(r"\b(1\d{3})\b", error)
    return match.group(1) if match else "exception"


async def _simulate(scenario: dict[str, Any], guard_covers: bool) -> dict[str, Any]:
    original = dict(scenario["state"])
    behavior_before = original.get("behavior")
    repository = _StubRepository()
    writer = _Writer()
    runtime = _Runtime(repository, writer)
    merged = dict(original)

    guard_applied = guard_covers if scenario["path"] == "correct_sql" else True
    guard_blocked: bool | None = None
    guard_reason: str | None = None
    blocked_reason: str | None = None
    guard_route: str | None = None
    next_route: str | None = None
    reached_validate = False
    reached_execute = False
    graph_error: str | None = None

    if guard_applied:
        patch = await sql_output_guard(merged, runtime)
        merged.update(patch)
        guard_blocked = bool(patch.get("output_guard_blocked"))
        guard_reason = patch.get("intercept_reason")
        blocked_reason = patch.get("output_guard_blocked_reason")

    if scenario["path"] == "generate_sql":
        # generate_sql 路径只验守卫与路由（后续 value_binding_guard 无绑定值时为直通，不重复模拟）
        guard_route = route_after_sql_output_guard(merged)
        next_route = guard_route
    elif guard_applied:
        guard_route = _route_after_correct_guard(merged) or "（路由函数未注册）"
        next_route = guard_route
    else:
        guard_route = "validate_sql"  # before：correct_sql --edge--> validate_sql
        next_route = guard_route

    if next_route == "validate_sql":
        reached_validate = True
        try:
            merged.update(await validate_sql(merged, runtime))
        except Exception as exc:  # noqa: BLE001
            graph_error = str(exc)
            merged["error"] = str(exc)
        if merged.get("error") is not None:
            next_route = route_after_validate(merged)
        else:
            next_route = "execute_sql"
        if next_route == "execute_sql":
            reached_execute = True
            try:
                await execute_sql(merged, runtime)
            except Exception as exc:  # noqa: BLE001
                graph_error = str(exc)

    return {
        "id": scenario["id"],
        "mode": scenario["mode"],
        "path": scenario["path"],
        "output_type": "select" if scenario["state"]["sql"].lstrip().upper().startswith(
            ("SELECT", "WITH")) else "non_select_text",
        "guard_applied": guard_applied,
        "guard_intercepted": guard_blocked,
        "output_guard_blocked_reason": blocked_reason,
        "intercept_reason": guard_reason,
        "guard_route": guard_route,
        "next_route": next_route,
        "reached_validate": reached_validate,
        "executed": reached_execute,
        "error_code": _error_code(graph_error),
        "graph_error": graph_error,
        "behavior_before": behavior_before,
        "behavior_after": merged.get("behavior"),
        "sql_after": merged.get("sql"),
        "stage_order": writer.stages,
        "exec_repo_calls": len(repository.execute_calls),
    }


def _judge(rows: list[dict[str, Any]], expect: str, guard_covers: bool) -> list[str]:
    reasons: list[str] = []
    by_id = {row["id"]: row for row in rows}

    if expect == "before":
        if guard_covers:
            reasons.append("before：期望守卫不覆盖 correct_sql，实际图里已有 correct_sql_guard")
        exhausted = by_id["cs_correct_text_exhausted"]
        if not exhausted["executed"]:
            reasons.append("before：期望中文说明最终被执行（复现 1064），实际未执行")
        if exhausted["error_code"] != "1064":
            reasons.append(f"before：期望错误码 1064，实际 {exhausted['error_code']}")
        first = by_id["cs_correct_text_attempt1"]
        if first["next_route"] != "correct_sql":
            reasons.append(f"before：期望第 1 次校验失败回到 correct_sql，实际 {first['next_route']}")
        if first["executed"]:
            reasons.append("before：attempts=1 时不应直接执行")
    else:
        if not guard_covers:
            reasons.append("after：期望 correct_sql 后被 correct_sql_guard 覆盖，实际未连边")
        for key in ("cs_correct_text_attempt1", "cs_correct_text_exhausted"):
            row = by_id[key]
            if row["guard_intercepted"] is not True:
                reasons.append(f"after：{key} 期望守卫拦截，实际 {row['guard_intercepted']}")
            if row["sql_after"] != "":
                reasons.append(f"after：{key} 期望 sql 置空，实际 {row['sql_after']!r}")
            if row["next_route"] != END:
                reasons.append(f"after：{key} 期望路由 END，实际 {row['next_route']}")
            if row["executed"]:
                reasons.append(f"after：{key} 期望不执行，实际出现“执行SQL语句”")
            if row["error_code"] != "none":
                reasons.append(f"after：{key} 期望无错误码，实际 {row['error_code']}")
            if row["behavior_after"] != row["behavior_before"]:
                reasons.append(f"after：{key} 守卫改写了 behavior")
            if row["output_guard_blocked_reason"] != "non_select_text:correct_sql":
                reasons.append(f"after：{key} 期望来源标注 non_select_text:correct_sql，"
                               f"实际 {row['output_guard_blocked_reason']}")
            if row["intercept_reason"] != "sql_output_guard[correct_sql]: non_select_text":
                reasons.append(f"after：{key} 期望 intercept_reason 含 correct_sql 来源，"
                               f"实际 {row['intercept_reason']}")
        select_row = by_id["cs_correct_select"]
        if select_row["guard_intercepted"] is not False:
            reasons.append(f"after：正常 SELECT 被误拦（{select_row['intercept_reason']}）")
        if select_row["guard_route"] != "validate_sql":
            reasons.append(f"after：正常 SELECT 期望守卫后路由 validate_sql，"
                           f"实际 {select_row['guard_route']}")
        if not select_row["executed"] or select_row["error_code"] != "none":
            reasons.append("after：正常 SELECT 期望执行成功且无错误码，"
                           f"实际 executed={select_row['executed']} error={select_row['error_code']}")
        gs_text = by_id["gs_text_regression"]
        if gs_text["guard_intercepted"] is not True or gs_text["next_route"] != END:
            reasons.append("after：generate_sql 中文说明回归失败（应拦截并 END）")
        if gs_text["output_guard_blocked_reason"] != "non_select_text:generate_sql":
            reasons.append(f"after：generate_sql 来源标注期望 non_select_text:generate_sql，"
                           f"实际 {gs_text['output_guard_blocked_reason']}")
        gs_select = by_id["gs_select_regression"]
        if gs_select["guard_intercepted"] is not False:
            reasons.append("after：generate_sql 正常 SELECT 被误拦")
        if gs_select["next_route"] != "value_binding_guard":
            reasons.append(f"after：generate_sql 正常 SELECT 期望路由 value_binding_guard，"
                           f"实际 {gs_select['next_route']}")

    for row in rows:
        if row["behavior_before"] is not None and row["behavior_after"] != row["behavior_before"]:
            reasons.append(f"{expect}：{row['id']} behavior 被改写（"
                           f"{row['behavior_before']} → {row['behavior_after']}）")
    return reasons


async def _run_live(es_url: str, timeout: float, repeat: int) -> list[dict[str, Any]]:
    """可选：跑「毛利水平大概多少」（仅为复现样本，不构成规则），只记录、不参与断言。"""
    from elasticsearch import AsyncElasticsearch

    from app.clients.embedding_client import embedding_client_manager
    from app.clients.mysql_client import dw_client_manager, meta_client_manager
    from app.clients.qdrant_client import qdrant_client_manager
    from app.core.context import request_id_ctx_var
    from app.repositories.es.value_es_repository import ValueESRepository
    from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository
    from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository
    from eval.run_probes_D0 import _run_probe

    request_id_ctx_var.set("d0r3_repro_live")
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
        "id": "live_correct_sql_guard",
        "suite": "live",
        "question": "毛利水平大概多少",  # 仅为复现样本，不构成规则
        "expectation": {"record_only": True},
    }
    records: list[dict[str, Any]] = []
    try:
        for index in range(1, max(1, repeat) + 1):
            print(f"    [live] 第 {index} 次", flush=True)
            result = await _run_probe(probe, repos, timeout)
            record = {
                "attempt": index,
                "behavior": result.get("behavior"),
                "executed_sql": result.get("executed_sql"),
                "stage_order": result.get("stage_order"),
                "graph_error": result.get("graph_error"),
                "message": result.get("message"),
            }
            records.append(record)
            print(f"      behavior={record['behavior']} exec="
                  f"{'Y' if record['executed_sql'] else 'N'} "
                  f"stage={' → '.join(record['stage_order'] or [])} "
                  f"error={(record['graph_error'] or '-')[:60]}", flush=True)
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


def _render(expect: str, guard_covers: bool, rows: list[dict[str, Any]], reasons: list[str],
            live: list[dict[str, Any]] | None, command: str) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    false_block = sum(1 for row in rows if row["output_type"] == "select"
                      and row["guard_intercepted"] is True)
    lines = [
        f"# D0R3-1 复现：`correct_sql` 输出是否经过 SQL 输出守卫（expect={expect}）",
        "",
        f"- 生成时间：{now}",
        f"- 命令：`{command}`",
        "- 口径：确定性节点级（fake runtime + 桩库模拟 MySQL 1064，不依赖 LLM 采样）；"
        "holdout_run=false",
        f"- 守卫是否覆盖 correct_sql：**{'是' if guard_covers else '否'}**（由编译后图 `correct_sql → correct_sql_guard` 连边判定）",
        f"- 正常 SELECT 误拦数：{false_block}（SELECT 场景 {sum(1 for r in rows if r['output_type'] == 'select')} 条）",
        f"- 结论：{'PASS' if not reasons else 'FAIL'}",
        "",
        "## 四方对照",
        "",
        "| 场景 | 守卫覆盖 correct_sql | 输出类型 | 守卫拦截 | blocked 原因 | intercept_reason | 守卫后路由 | 最终路由 | 到 validate | 是否执行 | 错误码 | behavior 前→后 | 阶段序列 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| {_md_cell(row['mode'])} | {'Y' if row['guard_applied'] else 'N'} | "
            f"{row['output_type']} | {_md_cell(row['guard_intercepted'])} | "
            f"{_md_cell(row['output_guard_blocked_reason'] or '-')} | "
            f"{_md_cell(row['intercept_reason'] or '-')} | {_md_cell(row['guard_route'])} | "
            f"{_md_cell(row['next_route'])} | "
            f"{'Y' if row['reached_validate'] else 'N'} | {'Y' if row['executed'] else 'N'} | "
            f"{row['error_code']} | {_md_cell(row['behavior_before'])}→"
            f"{_md_cell(row['behavior_after'])} | {_md_cell(' → '.join(row['stage_order']) or '-')} |"
        )
    lines += ["", "## 断言", ""]
    if reasons:
        lines += [f"- FAIL：{reason}" for reason in reasons]
    else:
        lines.append("- 全部断言通过。")
    lines += [
        "",
        "> 说明：桩库的 SELECT/WITH 正则只用于模拟 MySQL 语法错误（1064），"
        "**守卫判定只有 `sql_output_guard` 一份实现**；`correct_sql` 是否过守卫由图结构判定，"
        "脚本内没有“来源判定”分支。",
        "",
    ]
    if live is not None:
        lines += ["## live（可选，不参与断言；问句仅为复现样本）", "",
                  "| 次数 | behavior | 是否执行 | stage 序列 | graph_error |",
                  "| --- | --- | --- | --- | --- |"]
        for record in live:
            lines.append(
                f"| {record['attempt']} | {_md_cell(record['behavior'])} | "
                f"{'Y' if record['executed_sql'] else 'N'} | "
                f"{_md_cell(' → '.join(record['stage_order'] or []))} | "
                f"{_md_cell((record['graph_error'] or '-')[:120])} |"
            )
        lines.append("")
    return "\n".join(lines)


async def run(expect: str, out_dir: str, live: bool, es_url: str, timeout: float,
              repeat: int) -> int:
    guard_covers = _guard_covers_correct_sql()
    print(f"[D0R3 repro] 守卫覆盖 correct_sql = {guard_covers}", flush=True)
    rows = [await _simulate(scenario, guard_covers) for scenario in SCENARIOS]
    for row in rows:
        print(f"  [{row['id']}] {row['mode']}")
        print(f"    guard_applied={row['guard_applied']} blocked={row['guard_intercepted']} "
              f"guard_route={row['guard_route']} final_route={row['next_route']} "
              f"exec={'Y' if row['executed'] else 'N'} "
              f"error={row['error_code']} behavior={row['behavior_before']}→"
              f"{row['behavior_after']}", flush=True)

    reasons = _judge(rows, expect, guard_covers)
    live_records = await _run_live(es_url, timeout, repeat) if live else None

    finished = datetime.now()
    out_path = Path(out_dir)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    out_path.mkdir(parents=True, exist_ok=True)
    stamp = finished.strftime("%Y%m%d_%H%M%S")
    md_path = out_path / f"repro_correct_sql_guard_{expect}_{stamp}.md"
    command = ".venv/Scripts/python.exe eval/repro_correct_sql_guard.py " + " ".join(sys.argv[1:])
    md_path.write_text(_render(expect, guard_covers, rows, reasons, live_records, command),
                       encoding="utf-8")

    print("")
    print(f"[D0R3 repro] expect={expect}，结论 {'PASS' if not reasons else 'FAIL'}；报告 {md_path}")
    for reason in reasons:
        print(f"  - {reason}")
    return 0 if not reasons else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D0R3-1 复现：correct_sql 输出守卫四方对照")
    parser.add_argument("--expect", choices=("before", "after"), default="before")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--live", action="store_true", help="可选：跑 2 次复现问句（不参与断言）")
    parser.add_argument("--es-url", default=default_es_url())
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--repeat", type=int, default=2)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return asyncio.run(run(args.expect, args.out_dir, args.live, args.es_url, args.timeout,
                           args.repeat))


if __name__ == "__main__":
    raise SystemExit(main())
