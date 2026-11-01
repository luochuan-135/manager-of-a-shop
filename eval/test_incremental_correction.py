"""B4 增量纠错探针（dev30 环境、无 LLM 生成）：注入 3 类 DBMS 错误，验证局部修复成功率。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/test_incremental_correction.py

输出：
    eval/reports/incremental_correction_check.json

说明：
- 上下文（table_infos/metric_infos/date_info/db_info）复用 run_direct 的 meta 加载函数；
- 每个案例最多 2 次修复（与 graph 的 MAX_CORRECTION_ATTEMPTS 一致），每次修复都重新 validate；
- 统计仅本次纠错链路的额外 token（TokenUsageCallback），不含 generate_sql。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_core.output_parsers import StrOutputParser  # noqa: E402
from langchain_core.prompts import PromptTemplate  # noqa: E402

from app.agent.graph import MAX_CORRECTION_ATTEMPTS  # noqa: E402
from app.agent.llm import llm  # noqa: E402
from app.agent.nodes.generate_sql import _clean_sql  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.config.app_config import app_config  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.prompt.prompt_loader import load_prompt  # noqa: E402
from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402

import eval.run_eval as runner  # noqa: E402
from eval.run_direct import _date_info, _load_meta_infos  # noqa: E402

OUT_PATH = PROJECT_ROOT / "eval" / "reports" / "incremental_correction_check.json"

CASES = (
    {
        "name": "bad_column",
        "kind": "列名错误",
        "query": "3 月份有多少位不同的客户下过单？",
        "bad_sql": ("SELECT COUNT(DISTINCT customer_idd) AS customer_count "
                    "FROM fact_order WHERE date_id BETWEEN 20250301 AND 20250331"),
    },
    {
        "name": "bad_table",
        "kind": "表名错误",
        "query": "华东大区覆盖了哪几个省份？",
        "bad_sql": "SELECT province FROM dim_regions WHERE region_name = '华东'",
    },
    {
        "name": "bad_syntax",
        "kind": "语法错误",
        "query": "2 月 14 日当天一共发生了多少笔订单？",
        "bad_sql": "SELECT COUNT(order_id) FORM fact_order WHERE date_id = 20250214",
    },
)


async def _validate(sql: str) -> tuple[bool, str | None]:
    try:
        async with dw_client_manager.session_factory() as dw_session:
            await DWMySQLRepository(dw_session).validate_sql(sql)
        return True, None
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {str(exc).splitlines()[0]}"


async def _execute(sql: str) -> tuple[list[dict] | None, str | None]:
    try:
        async with dw_client_manager.session_factory() as dw_session:
            return await DWMySQLRepository(dw_session).execute_sql(sql), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


async def run_case(case: dict, table_infos: list[dict], metric_infos: list[dict],
                   date_info: dict, db_info: dict) -> dict:
    started = time.perf_counter()
    bad_sql = case["bad_sql"]
    bad_validate_ok, dbms_error = await _validate(bad_sql)

    prompt = PromptTemplate(template=load_prompt("correct_sql"),
                            input_variables=["query", "sql", "error", "table_infos", "metric_infos",
                                             "date_info", "db_info"])
    chain = prompt | llm | StrOutputParser()

    handler = runner.TokenUsageCallback()
    sql = bad_sql
    error = dbms_error
    attempts = 0
    response = ""
    validate_ok = bad_validate_ok
    while not bad_validate_ok and error and attempts < MAX_CORRECTION_ATTEMPTS:
        response = _clean_sql(await chain.ainvoke(
            {"query": case["query"], "sql": sql, "error": error, "table_infos": table_infos,
             "metric_infos": metric_infos, "date_info": date_info, "db_info": db_info},
            config={"callbacks": [handler]},
        ))
        attempts += 1
        sql = response
        validate_ok, error = await _validate(sql)

    rows, exec_error = await _execute(sql) if validate_ok else (None, None)
    row_count = len(rows) if rows is not None else None
    tokens = handler.snapshot()
    latency_ms = round((time.perf_counter() - started) * 1000, 1)

    return {
        "name": case["name"],
        "kind": case["kind"],
        "query": case["query"],
        "bad_sql": bad_sql,
        "bad_validate_failed": not bad_validate_ok,
        "dbms_error": dbms_error,
        "repaired_sql": sql,
        "repair_attempts": attempts,
        "validate_ok": validate_ok,
        "remaining_error": error,
        "exec_ok": exec_error is None and rows is not None,
        "exec_error": exec_error,
        "row_count": row_count,
        "rows_positive": bool(row_count and row_count > 0),
        "extra_input_tokens": tokens["input_tokens"],
        "extra_output_tokens": tokens["output_tokens"],
        "extra_total_tokens": tokens["total_tokens"],
        "llm_calls": tokens["llm_calls"],
        "latency_ms": latency_ms,
    }


async def run() -> int:
    request_id_ctx_var.set("correction_probe")
    meta_client_manager.init()
    dw_client_manager.init()
    table_infos: list[dict] = []
    metric_infos: list[dict] = []
    db_info: dict = {}
    try:
        async with meta_client_manager.session_factory() as meta_session:
            table_infos, metric_infos = await _load_meta_infos(meta_session)
        async with dw_client_manager.session_factory() as dw_session:
            db_info = await DWMySQLRepository(dw_session).get_db_info()

        cases = []
        for case in CASES:
            print(f"[probe] {case['name']} ({case['kind']}) ...", flush=True)
            result = await run_case(case, table_infos, metric_infos, _date_info(), db_info)
            cases.append(result)
            print(f"    validate_ok={result['validate_ok']} rows={result['row_count']} "
                  f"attempts={result['repair_attempts']} extra_tokens={result['extra_total_tokens']} "
                  f"latency={result['latency_ms']}ms", flush=True)
    finally:
        for closer in (dw_client_manager.close, meta_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass

    success = sum(1 for case in cases if case["validate_ok"] and case["rows_positive"])
    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "model": app_config.llm.model_name,
        "max_correction_attempts": MAX_CORRECTION_ATTEMPTS,
        "correct_sql_prompt_sha256": hashlib.sha256(
            (PROJECT_ROOT / "prompts" / "correct_sql.prompt").read_bytes()).hexdigest(),
        "table_count": len(table_infos),
        "metric_count": len(metric_infos),
        "total": len(cases),
        "success": success,
        "success_rate": round(success / len(cases), 4),
        "all_success": success == len(cases),
        "cases": cases,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=" * 68)
    print(f"增量纠错探针：{success}/{len(cases)} 成功（validate_ok 且返回行）")
    print(f"报告：{OUT_PATH}")
    print("=" * 68)
    return 0 if success == len(cases) else 1


def main() -> int:
    try:
        return asyncio.run(run())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
