"""A08-006: QuerySchema.query min_length=1 / max_length=2000 and whitespace stripping."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schemas.chat import QuerySchema  # noqa: E402


def test_query_2000_chars_is_allowed():
    q = "a" * 2000
    assert len(QuerySchema(query=q).query) == 2000


def test_query_2001_chars_is_422():
    with pytest.raises(ValidationError):
        QuerySchema(query="a" * 2001)


@pytest.mark.parametrize("value", ["", " ", "   ", "\n\t  "])
def test_empty_or_whitespace_query_is_422(value):
    with pytest.raises(ValidationError):
        QuerySchema(query=value)


def test_query_is_stripped_before_length_check():
    assert QuerySchema(query="  hello  ").query == "hello"
    assert QuerySchema(query=" " + "a" * 2000 + " ").query == "a" * 2000


def test_http_query_limits_return_422_or_200():
    app = FastAPI()

    @app.post("/api/query")
    async def query(q: QuerySchema):
        return {"len": len(q.query)}

    client = TestClient(app)
    assert client.post("/api/query", json={"query": "a" * 2000}).status_code == 200
    assert client.post("/api/query", json={"query": "a" * 2001}).status_code == 422
    assert client.post("/api/query", json={"query": ""}).status_code == 422
    assert client.post("/api/query", json={"query": "   "}).status_code == 422
    assert client.post("/api/query", json={"query": 3}).status_code == 422
    assert client.post("/api/query", json={}).status_code == 422
