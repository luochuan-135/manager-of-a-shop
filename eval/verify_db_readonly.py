r"""Live, read-only verification for the data-agent MySQL account (A08-001/A08-004).

Requires the real MySQL (host 13307) and deploy/.env DB_USER/DB_PASSWORD (SELECT-only).
It performs a denied UPDATE ... WHERE 1=0 via the application account and checks the
row-count/sum before/after, so business data is not changed.

Run: .venv\Scripts\python.exe eval\verify_db_readonly.py
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

import asyncmy

ROOT = Path(__file__).resolve().parents[1]


def _load_env() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (ROOT / "deploy" / ".env").read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=13307)
    args = ap.parse_args()
    env = _load_env()
    user = env.get("DB_USER") or "dataagent_ro"
    pw = env.get("DB_PASSWORD", "")
    conn = await asyncmy.connect(host=args.host, port=args.port, user=user, password=pw, database="dw")
    async with conn.cursor() as cur:
        await cur.execute("SELECT CURRENT_USER()")
        print("current_user", await cur.fetchone())
        await cur.execute("SHOW GRANTS FOR CURRENT_USER()")
        print("grants", await cur.fetchall())
        await cur.execute("SELECT COUNT(*), COALESCE(SUM(order_amount),0) FROM fact_order")
        before = await cur.fetchone()
        denied = False
        try:
            await cur.execute("UPDATE fact_order SET order_amount = order_amount WHERE 1=0")
        except asyncmy.errors.OperationalError as exc:
            denied = True
            print("write_attempt", type(exc).__name__, exc.args)
        await cur.execute("SELECT COUNT(*), COALESCE(SUM(order_amount),0) FROM fact_order")
        after = await cur.fetchone()
        print("before", before, "after", after)
        assert denied, "application account write attempt was not denied"
        assert before == after, "business data changed"
    conn.close()
    print("PASS: application DB account is SELECT-only and a write attempt is denied; data unchanged")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
