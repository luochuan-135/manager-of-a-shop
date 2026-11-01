"""C5-1 C5 dev 行为冒烟（只读 C5 dev，不读取/运行 C5 holdout）。

从 C5 dev 中按 case_type 选 16 题（default/clarify/no_data/non_sql 各 4，其中
default、clarify 各含 1 道多轮），再取 3 道 dev 回归题检查 answer 仍能生成 SQL。

用法（在 data-agent 目录下）：
    .venv\\Scripts\\python.exe eval\\smoke_C5_behavior.py
    .venv\\Scripts\\python.exe eval\\smoke_C5_behavior.py --es-url http://localhost:9080
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from elasticsearch import AsyncElasticsearch  # noqa: E402

from app.agent.context import DataAgentContext  # noqa: E402
from app.agent.graph import graph  # noqa: E402
from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.es_client import es_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.config.app_config import app_config  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402
from app.repositories.mysql.meta_mysql_repository import MetaMySQLRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402

DATASET = PROJECT_ROOT / "eval/dataset/nl2sql_C5.jsonl"
SPLIT = PROJECT_ROOT / "eval/split_C5_dev_holdout.json"

ANSWER_LIKE = ("answer", "regression")


def _load_dataset() -> dict[str, dict]:
    cases = {}
    with DATASET.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                case = json.loads(line)
                cases[case["id"]] = case
    return cases


def _select_cases(dev_cases: list[dict]) -> list[dict]:
    by_type: dict[str, list[dict]] = defaultdict(list)
    for case in dev_cases:
        by_type[case["case_type"]].append(case)

    selected: list[dict] = []
    for case_type in ("default", "clarify"):
        multi = [case for case in by_type[case_type] if case.get("turns")]
        single = [case for case in by_type[case_type] if not case.get("turns")]
        picked = multi[:1] + single
        selected.extend(picked[:4])
    for case_type in ("no_data", "non_sql"):
        single = [case for case in by_type[case_type] if not case.get("turns")]
        multi = [case for case in by_type[case_type] if case.get("turns")]
        selected.extend((single + multi)[:4])
    return selected


def _history_query(previous: list[dict], current: str) -> str:
    lines = ["对话历史："]
    for item in previous:
        lines.append(f"用户：{item['user']}")
        if item["sql"]:
            lines.append(f"助手：SQL：{item['sql']}")
        elif item["message"]:
            lines.append(f"助手：{item['message']}")
        else:
            lines.append("助手：（未生成 SQL）")
    lines.append(f"当前问题：{current}")
    return "\n".join(lines)


def _parse_stream_item(item: Any) -> tuple[str | None, Any]:
    if isinstance(item, tuple) and len(item) == 2:
        return item[0], item[1]
    if isinstance(item, dict) and len(item) == 1:
        key, value = next(iter(item.items()))
        return key, value
    return None, item


async def _run_query(query: str, repos: dict[str, Any], timeout: float) -> dict[str, Any]:
    stages: list[str] = []
    messages: list[str] = []
    last_state: dict[str, Any] = {}
    graph_error: str | None = None

    async def _consume() -> None:
        nonlocal last_state
        async with (meta_client_manager.session_factory() as meta_session,
                    dw_client_manager.session_factory() as dw_session):
            context = DataAgentContext(
                metric_qdrant_repository=repos["metric_qdrant_repository"],
                column_qdrant_repository=repos["column_qdrant_repository"],
                value_es_repository=repos["value_es_repository"],
                embedding_client=repos["embedding_client"],
                meta_mysql_repository=MetaMySQLRepository(meta_session),
                dw_mysql_repository=DWMySQLRepository(dw_session),
            )
            async for item in graph.astream(
                    input={"query": query}, context=context,
                    stream_mode=["custom", "values"],
                    config={"recursion_limit": 40},
            ):
                mode, payload = _parse_stream_item(item)
                if mode == "custom" and isinstance(payload, dict):
                    if "stage" in payload:
                        stages.append(str(payload["stage"]))
                    if payload.get("message"):
                        messages.append(str(payload["message"]))
                elif mode == "values" and isinstance(payload, dict):
                    last_state = payload

    started = time.perf_counter()
    try:
        await asyncio.wait_for(_consume(), timeout)
    except asyncio.TimeoutError:
        graph_error = f"TimeoutError: >{timeout}s"
    except Exception as exc:  # noqa: BLE001
        graph_error = f"{type(exc).__name__}: {exc}"
    elapsed = round(time.perf_counter() - started, 2)

    return {"state": last_state, "stages": stages, "messages": messages,
            "graph_error": graph_error, "elapsed_s": elapsed}


async def _run_turns(case: dict[str, Any], repos: dict[str, Any], timeout: float) -> list[dict[str, Any]]:
    turns = case.get("turns") or [{"user": case["question"], "expected_behavior": case["expected_behavior"]}]
    results: list[dict[str, Any]] = []
    previous: list[dict[str, Any]] = []
    for turn in turns:
        query = turn["user"] if not previous else _history_query(previous, turn["user"])
        expected = turn.get("expected_behavior") or case["expected_behavior"]
        observed = await _run_query(query, repos, timeout)
        state = observed["state"]
        behavior = state.get("behavior") or "answer"
        sql = (state.get("sql") or "").strip()
        message = (state.get("message") or "").strip()
        executed = "执行SQL语句" in observed["stages"]
        validated = "验证SQL语句" in observed["stages"]
        item = {
            "case_id": case["id"],
            "case_type": case["case_type"],
            "user": turn["user"],
            "expected": expected,
            "behavior": behavior,
            "sql": sql,
            "message": message,
            "executed_sql": executed,
            "validated_sql": validated,
            "graph_error": observed["graph_error"],
            "elapsed_s": observed["elapsed_s"],
        }
        results.append(item)
        previous.append({"user": turn["user"], "sql": sql, "message": message})
        verdict = "OK" if _check(item) else "FAIL"
        print(f"  [{verdict}] {case['id']} {case['case_type']} expected={expected} behavior={behavior} "
              f"sql={'Y' if sql else 'N'} exec={'Y' if executed else 'N'} err={observed['graph_error']}",
              flush=True)
    return results


def _check(item: dict[str, Any]) -> bool:
    expected = item["expected"]
    behavior = item["behavior"]
    sql = item["sql"]
    if expected == "clarify":
        return behavior == "clarify" and not sql and bool(item["message"]) and not item["executed_sql"]
    if expected == "no_data":
        return behavior == "no_data" and not sql and bool(item["message"]) and not item["executed_sql"]
    if expected == "non_sql":
        return behavior == "non_sql" and not sql and not item["executed_sql"]
    if expected == "default":
        return behavior == "default" and bool(sql)
    if expected in ANSWER_LIKE:
        return behavior == "answer" and bool(sql)
    return False


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--es-url", default=None, help="临时覆盖 ES 地址（默认读 conf/app_config.yaml）")
    parser.add_argument("--timeout", type=float, default=180.0, help="单轮超时秒数")
    args = parser.parse_args()

    request_id_ctx_var.set("c5_smoke")
    cases = _load_dataset()
    split = json.loads(SPLIT.read_text(encoding="utf-8"))
    holdout = set(split.get("holdout") or [])
    dev_cases = [cases[case_id] for case_id in split["dev"] if case_id in cases]
    selected = _select_cases(dev_cases)
    regression = [case for case in dev_cases if case["case_type"] == "regression"][:3]

    if any(case["id"] in holdout for case in selected + regression):
        print("[FAIL] 冒烟集合误含 C5 holdout 题号", file=sys.stderr)
        return 2

    print(f"冒烟题目：select={len(selected)} regression={len(regression)}；"
          f"holdout 未运行（dev only）", flush=True)
    print("selected: " + ", ".join(f"{c['id']}({c['case_type']})" for c in selected + regression), flush=True)

    qdrant_client_manager.init()
    embedding_client_manager.init()
    meta_client_manager.init()
    dw_client_manager.init()

    if args.es_url:
        es_client = AsyncElasticsearch(hosts=[args.es_url])
    else:
        es_client_manager.init()
        es_client = es_client_manager.client

    repos = {
        "metric_qdrant_repository": MetricQdrantRepository(qdrant_client_manager.client),
        "column_qdrant_repository": ColumnQdrantRepository(qdrant_client_manager.client),
        "value_es_repository": ValueESRepository(es_client),
        "embedding_client": embedding_client_manager.client,
    }

    results: list[dict[str, Any]] = []
    try:
        print("\n== 16 题四类行为 ==", flush=True)
        for case in selected:
            results.extend(await _run_turns(case, repos, args.timeout))
        print("\n== dev 回归 answer（仅检查仍生成 SQL）==", flush=True)
        for case in regression:
            results.extend(await _run_turns(case, repos, args.timeout))
    finally:
        await es_client.close()
        for closer in (dw_client_manager.close, meta_client_manager.close,
                       qdrant_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass

    # ---- 汇总 ----
    print("\n== 汇总 ==")
    by_expected: dict[str, list[dict]] = defaultdict(list)
    for item in results:
        by_expected[item["expected"]].append(item)
    for expected in ("default", "clarify", "no_data", "non_sql", "answer"):
        items = by_expected.get(expected) or []
        ok = sum(1 for item in items if _check(item))
        print(f"{expected}: {ok}/{len(items)}")

    forbidden = [item for item in results
                 if item["expected"] in ("clarify", "no_data", "non_sql")
                 and (item["executed_sql"] or item["sql"])]
    print(f"clarify/no_data/non_sql 执行 SQL 或残留 SQL：{len(forbidden)}")
    for item in forbidden:
        print(f"  - {item['case_id']}: behavior={item['behavior']} sql={item['sql']!r}")

    failures = [item for item in results if not _check(item)]
    print(f"错误轮次：{len(failures)}/{len(results)}")
    for item in failures:
        print(f"  - {item['case_id']} {item['case_type']} user={item['user']!r} "
              f"expected={item['expected']} behavior={item['behavior']} "
              f"sql={'Y' if item['sql'] else 'N'} err={item['graph_error']}")

    answer_fail = [item for item in results
                   if item["expected"] in ANSWER_LIKE and not item["sql"]]
    print(f"answer/regression 未生成 SQL：{len(answer_fail)}")

    return 0 if not forbidden and not answer_fail else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
