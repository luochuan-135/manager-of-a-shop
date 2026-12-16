"""execute_sql 沙箱：行数上限、截断标记、会话级超时设置（离线单测）。

不连真实 MySQL：用假 AsyncSession 记录实际执行的 SQL，断言行为。
"""

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repositories.mysql.dw_mysql_repository import DWMySQLRepository  # noqa: E402


class _FakeMappings:
    def __init__(self, rows):
        self._rows = rows

    def fetchmany(self, size):
        return self._rows[:size]


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return _FakeMappings(self._rows)


class _FakeSession:
    def __init__(self, rows):
        self.rows = rows
        self.calls: list[str] = []

    async def execute(self, statement, params=None):
        self.calls.append(str(statement))
        if "MAX_EXECUTION_TIME" in str(statement):
            return _FakeResult([])
        return _FakeResult(self.rows)


def _run(rows, env=None, cap=None):
    os.environ.pop("DW_SQL_MAX_ROWS", None)
    os.environ.pop("DW_SQL_TIMEOUT_MS", None)
    if env:
        os.environ.update(env)
    session = _FakeSession(rows)
    repo = DWMySQLRepository(session)
    out = asyncio.run(repo.execute_sql("select * from dwd_order"))
    for key in ("DW_SQL_MAX_ROWS", "DW_SQL_TIMEOUT_MS"):
        os.environ.pop(key, None)
    return out, repo, session


def test_default_returns_all_rows_without_truncation():
    rows = [{"id": i} for i in range(5)]
    out, repo, _ = _run(rows)
    assert out == rows
    assert repo.last_truncated is False


def test_row_cap_truncates_and_flags():
    rows = [{"id": i} for i in range(10)]
    out, repo, _ = _run(rows, env={"DW_SQL_MAX_ROWS": "3"})
    assert len(out) == 3
    assert repo.last_truncated is True


def test_exact_row_cap_is_not_flagged_as_truncated():
    rows = [{"id": i} for i in range(3)]
    out, repo, _ = _run(rows, env={"DW_SQL_MAX_ROWS": "3"})
    assert out == rows
    assert repo.last_truncated is False


def test_timeout_issue_set_statement_first():
    rows = [{"id": 1}]
    out, repo, session = _run(rows, env={"DW_SQL_TIMEOUT_MS": "1500"})
    assert out == rows
    assert "MAX_EXECUTION_TIME=1500" in session.calls[0]


def test_default_timeout_5000_and_session_readonly_are_set_before_select():
    rows = [{"id": 1}]
    out, repo, session = _run(rows)
    assert out == rows
    assert "MAX_EXECUTION_TIME=5000" in session.calls[0]
    assert "SET SESSION TRANSACTION READ ONLY" in session.calls
    assert session.calls[-1].lower().startswith("select * from dwd_order")


def test_readonly_setup_failure_blocks_query_fail_closed():
    class _FailReadonlySession(_FakeSession):
        async def execute(self, statement, params=None):
            self.calls.append(str(statement))
            if "TRANSACTION READ ONLY" in str(statement):
                raise RuntimeError("cannot set read only")
            return _FakeResult(self.rows)

    os.environ.pop("DW_SQL_MAX_ROWS", None)
    os.environ.pop("DW_SQL_TIMEOUT_MS", None)
    session = _FailReadonlySession([{"id": 1}])
    repo = DWMySQLRepository(session)
    try:
        raised = False
        try:
            asyncio.run(repo.execute_sql("select * from dwd_order"))
        except RuntimeError:
            raised = True
        assert raised
        assert not any(c.lower().startswith("select") for c in session.calls)
    finally:
        os.environ.pop("DW_SQL_MAX_ROWS", None)
        os.environ.pop("DW_SQL_TIMEOUT_MS", None)
