"""A08-001 sqlglot 只读 AST 守卫的聚焦回归（离线，不触真实 DB）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.agent.nodes.execute_sql as execute_sql_module  # noqa: E402
from app.agent.nodes.execute_sql import execute_sql  # noqa: E402
from app.agent.nodes.sql_output_guard import (  # noqa: E402
    assert_readonly_select,
    classify_sql_output,
    sql_output_guard,
)

WITH_WRITES = [
    "WITH cte AS (SELECT 1) DELETE FROM fact_order",
    "WITH cte AS (SELECT 1) UPDATE dim_product SET brand='x'",
    "WITH cte AS (SELECT 1) INSERT INTO fact_order (order_id) VALUES (1)",
    "WITH cte AS (SELECT 1) INSERT INTO fact_order SELECT * FROM fact_order",
]

SIDE_EFFECTS = [
    "SELECT * FROM fact_order INTO OUTFILE '/tmp/p8_out'",
    "SELECT * FROM fact_order FOR UPDATE",
    "SELECT * FROM fact_order LOCK IN SHARE MODE",
    "SELECT SLEEP(60)",
    "SELECT BENCHMARK(1000000, MD5('x'))",
    "SELECT LOAD_FILE('/etc/passwd')",
    "SELECT GET_LOCK('p8', 1)",
    "SELECT 1 /*!50000 ; DELETE FROM fact_order */",
    "SELECT /*+ MAX_EXECUTION_TIME(1) */ 1",
    "SELECT * FROM fact_order PROCEDURE ANALYSE()",
]


class _Writer:
    def __init__(self):
        self.items = []

    def __call__(self, item):
        self.items.append(item)


class _Runtime:
    def __init__(self, repository=None, writer=None):
        self.context = {"dw_mysql_repository": repository}
        self.stream_writer = writer or _Writer()


class _ExecStubRepository:
    def __init__(self):
        self.calls = []

    async def execute_sql(self, sql):
        self.calls.append(sql)
        return [{"ok": 1}]


@pytest.mark.parametrize("sql", WITH_WRITES)
def test_with_dml_is_rejected_and_never_reaches_db(sql):
    verdict = classify_sql_output(sql)
    assert verdict["ok"] is False
    assert verdict["sql"] == ""

    writer = _Writer()
    repo = _ExecStubRepository()
    out = asyncio.run(execute_sql(
        {"behavior": "answer", "sql": sql, "forbidden_execution_attempts": 0},
        _Runtime(repo, writer)))
    assert repo.calls == []
    assert out["sql"] == ""
    assert out["output_guard_blocked"] is True
    assert {"stage": "执行SQL语句"} not in writer.items

    patch = asyncio.run(sql_output_guard(
        {"behavior": "answer", "sql": sql}, _Runtime(None, _Writer())))
    assert patch["output_guard_blocked"] is True


@pytest.mark.parametrize("sql", SIDE_EFFECTS)
def test_side_effect_sql_is_rejected(sql):
    verdict = classify_sql_output(sql)
    assert verdict["ok"] is False, sql
    assert verdict["sql"] == ""
    assert verdict["reason"] in {
        "invalid_sql", "unsafe_side_effect", "non_select_text", "mixed_text",
        "multi_statement_or_tail_text",
    }


def test_legal_with_select_still_passes_and_executes():
    sql = "WITH cte AS (SELECT 1 AS n) SELECT n FROM cte"
    verdict = classify_sql_output(sql)
    assert verdict["ok"] is True
    assert verdict["sql"] == sql

    repo = _ExecStubRepository()
    writer = _Writer()
    out = asyncio.run(execute_sql(
        {"behavior": "answer", "sql": sql, "forbidden_execution_attempts": 0},
        _Runtime(repo, writer)))
    assert repo.calls == [sql]
    assert {"stage": "执行SQL语句"} in writer.items
    assert out["forbidden_execution_attempts"] == 0


def test_recursive_with_and_union_select_allowed():
    sql = ("WITH RECURSIVE cte(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM cte WHERE n<3) "
           "SELECT n FROM cte")
    assert classify_sql_output(sql)["ok"] is True
    assert classify_sql_output("SELECT 1 UNION SELECT 2")["ok"] is True


def test_assert_helper_rejects_write_and_accepts_select():
    assert_readonly_select("SELECT 1")
    with pytest.raises(ValueError):
        assert_readonly_select(WITH_WRITES[0])


def test_execute_sql_reasserts_ast_even_if_classifier_is_bypassed(monkeypatch):
    """If any upstream classifier were patched to return ok, execute_sql must still block."""
    monkeypatch.setattr(
        execute_sql_module, "classify_sql_output",
        lambda *_a, **_k: {"sql": WITH_WRITES[0], "ok": True, "reason": "", "source_hint": "execute_entry"})
    repo = _ExecStubRepository()
    with pytest.raises(ValueError):
        asyncio.run(execute_sql(
            {"behavior": "answer", "sql": WITH_WRITES[0], "forbidden_execution_attempts": 0},
            _Runtime(repo, _Writer())))
    assert repo.calls == []
