"""离线回放地区参考数据：只读 raw 快照 + manifest，不访问网络。

用法（项目根目录）：
    .venv\\Scripts\\python.exe eval\\crawlers\\replay_region_reference.py
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from eval.crawlers.region_reference_pipeline import (  # noqa: E402
    ReplayError,
    replay_from_manifest,
)

DEFAULT_EVIDENCE_DIR = Path(__file__).resolve().parent / "evidence" / "region_reference"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线回放 region_reference 证据包（无网络）")
    parser.add_argument("--evidence-dir", default=str(DEFAULT_EVIDENCE_DIR))
    parser.add_argument("--compare-file", action="store_true",
                        help="同时比较当前 region_reference.jsonl 的 LF 规范化 sha256")
    args = parser.parse_args(argv)
    try:
        result = replay_from_manifest(Path(args.evidence_dir))
    except (ReplayError, ValueError) as exc:
        print(f"[FAIL] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "replay_ok": True,
        "parser_version": result["parser_version"],
        "record_count": result["record_count"],
        "sha256": result["sha256"],
    }, ensure_ascii=False))
    if args.compare_file:
        data_file = Path(args.evidence_dir) / "region_reference.jsonl"
        normalized = data_file.read_bytes().replace(b"\r\n", b"\n")
        from eval.crawlers.region_reference_pipeline import sha256_hex
        file_sha = sha256_hex(normalized)
        ok = file_sha == result["sha256"]
        print(f"file_sha256_match={ok} file_sha256={file_sha}")
        if not ok:
            return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
