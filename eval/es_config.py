"""A08-008: eval ES URL single source (CLI --es-url still overrides).

Priority: explicit CLI flag (each script parser) -> ES_URL -> ES_HOST/ES_PORT ->
conf/app_config.yaml (es.host/es.port). Current host deployment ES is 9200 (75 docs).
No hard-coded 9080. Does not import app.agent / load models.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def default_es_url() -> str:
    env_url = (os.getenv("ES_URL") or os.getenv("EVAL_ES_URL") or "").strip()
    if env_url:
        return env_url.rstrip("/")
    host = (os.getenv("ES_HOST") or "").strip()
    port = (os.getenv("ES_PORT") or "").strip()
    if not host or not port:
        cfg_host, cfg_port = "localhost", 9200
        try:
            data = yaml.safe_load((ROOT / "conf" / "app_config.yaml").read_text(encoding="utf-8")) or {}
            es = data.get("es") or {}
            cfg_host = str(es.get("host") or cfg_host)
            cfg_port = int(es.get("port") or cfg_port)
        except Exception:
            pass
        host = host or cfg_host
        port = port or str(cfg_port)
    return f"http://{host}:{int(port)}"
