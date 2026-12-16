"""A08-008: eval ES URL default comes from ES_URL/ES_HOST+ES_PORT or conf/app_config.yaml (9200)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.es_config import default_es_url  # noqa: E402


def test_default_es_url_reads_conf_9200(monkeypatch):
    for key in ("ES_URL", "EVAL_ES_URL", "ES_HOST", "ES_PORT"):
        monkeypatch.delenv(key, raising=False)
    assert default_es_url() == "http://localhost:9200"


def test_es_url_env_override_wins(monkeypatch):
    monkeypatch.setenv("ES_URL", "http://example.test:9999/")
    assert default_es_url() == "http://example.test:9999"


def test_es_host_port_env_override(monkeypatch):
    monkeypatch.delenv("ES_URL", raising=False)
    monkeypatch.delenv("EVAL_ES_URL", raising=False)
    monkeypatch.setenv("ES_HOST", "es.internal")
    monkeypatch.setenv("ES_PORT", "19200")
    assert default_es_url() == "http://es.internal:19200"
