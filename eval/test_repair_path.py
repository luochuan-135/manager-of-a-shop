"""修复通道真实调用证据（一次 LLM 调用）。

用 `repair_sql_columns.prompt` + `app.agent.llm.llm` 走与 `generate_sql` 相同的
`repair_sql_columns_once` 逻辑：一次修复 + ORDER BY 不变式校验都会真实执行，
结果写入 `eval/reports/repair_path_check.json`。

用法（在 data-agent 目录下）：
    .venv\\Scripts\\python.exe eval\\test_repair_path.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agent.nodes.generate_sql import repair_sql_columns_once  # noqa: E402
from app.agent.sql_column_guard import (  # noqa: E402
    check_sql,
    format_violations,
    normalize_order_by,
    order_by_preserved,
)

OUTPUT_PATH = Path(__file__).resolve().parent / "reports" / "repair_path_check.json"

QUESTION = "列出下单次数最多的客户姓名和下单次数，按客户编号升序"
BAD_SQL = ("SELECT o.customer_id, COUNT(*) AS cnt\n"
           "FROM fact_order o\n"
           "GROUP BY o.customer_id\n"
           "ORDER BY cnt DESC, o.customer_id ASC\n"
           "LIMIT 5")

TABLE_INFOS = [
    {
        "name": "fact_order",
        "role": "fact",
        "description": "订单事实表",
        "columns": [
            {"name": "order_id", "type": "int", "role": "primary_key",
             "description": "订单编号", "alias": ["订单号"], "examples": ["1", "2"]},
            {"name": "customer_id", "type": "int", "role": "foreign_key",
             "description": "客户编号", "alias": ["客户编号"], "examples": ["1", "2"]},
        ],
    },
    {
        "name": "dim_customer",
        "role": "dim",
        "description": "客户维度表",
        "columns": [
            {"name": "customer_id", "type": "int", "role": "primary_key",
             "description": "客户编号", "alias": ["客户编号"], "examples": ["1", "2"]},
            {"name": "customer_name", "type": "varchar", "role": "dimension",
             "description": "客户姓名", "alias": ["姓名"], "examples": ["张三", "李四"]},
        ],
    },
]


async def main() -> int:
    violations = format_violations(check_sql(QUESTION, BAD_SQL))
    print(f"[1] 违规（修复前）: {violations}")

    outcome = await repair_sql_columns_once(QUESTION, BAD_SQL, violations, TABLE_INFOS)
    repaired_sql = outcome["repaired_sql"]
    accepted = bool(outcome["accepted"])
    order_by_kept = order_by_preserved(BAD_SQL, repaired_sql) if repaired_sql else None
    final_sql = repaired_sql if accepted else BAD_SQL
    remaining = (format_violations(check_sql(QUESTION, final_sql)) if accepted
                 else list(violations))

    print(f"[2] 修复后 SQL（LLM 原始输出，已清洗）:\n{repaired_sql}")
    print(f"[3] ORDER BY 是否保持: {order_by_kept}（原: {normalize_order_by(BAD_SQL)!r} / "
          f"修复后: {normalize_order_by(repaired_sql or '')!r}）")
    print(f"[4] 判定: {'接受修复' if accepted else '拒绝修复'}，原因: {outcome['rejected'] or '无'}")
    print(f"[5] 采用 SQL:\n{final_sql}")
    print(f"[6] 采用后的残留违规: {remaining}")

    payload = {
        "query": QUESTION,
        "bad_sql": BAD_SQL,
        "violations": violations,
        "repaired_sql": repaired_sql,
        "accepted": accepted,
        "rejected_reason": outcome["rejected"],
        "order_by_preserved": order_by_kept,
        "order_by_before": normalize_order_by(BAD_SQL),
        "order_by_after": normalize_order_by(repaired_sql or ""),
        "final_sql": final_sql,
        "remaining_violations": remaining,
        "table_infos": TABLE_INFOS,
        "llm_calls": 1,
    }
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[7] 结果已写入: {OUTPUT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
