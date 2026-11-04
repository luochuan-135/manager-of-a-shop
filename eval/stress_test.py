#!/usr/bin/env python3
"""D4 压测入口：对 POST /api/query（SSE）做并发冒烟/压测。

设计约束：
- 仅使用标准库（urllib + ThreadPoolExecutor），不新增依赖；
- 默认题目是通用 dev 题，**不读取 holdout**；如需指定题目用 --queries-file；
- 不打印、不落盘任何密钥；
- 失败样本只保留前 10 条，避免报告膨胀。

示例：
  .venv\\Scripts\\python.exe eval\\stress_test.py --dry-run
  .venv\\Scripts\\python.exe eval\\stress_test.py --concurrency 4 --requests 20
  .venv\\Scripts\\python.exe eval\\stress_test.py --concurrency 8 --requests 40 `
      --output eval\\reports\\STRESS_20261104.json
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

DEFAULT_QUERIES = [
    "帮我看下今年第一季度整体销售额怎么样",
    "按大区统计去年的订单数量",
    "今年每个月的销售额趋势如何",
    "销量最高的前五个商品是什么",
    "华东地区今年的客户数量有多少",
    "最近三个月各品类的退货率",
    "今年第一季度哪个渠道的销售额最高",
    "按门店统计今年的订单金额",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="D4 Text2SQL 并发压测（SSE）")
    parser.add_argument("--base-url", default="http://localhost:8000", help="API 根地址")
    parser.add_argument("--endpoint", default="/api/query", help="查询路由")
    parser.add_argument("--concurrency", type=int, default=4, help="并发线程数")
    parser.add_argument("--requests", type=int, default=20, help="总请求数")
    parser.add_argument("--timeout", type=float, default=180.0, help="单请求超时（秒）")
    parser.add_argument("--min-success-rate", type=float, default=0.95, help="成功率下限")
    parser.add_argument("--queries-file", default="", help="自定义题目文件（每行一题；不传则用内置 dev 题）")
    parser.add_argument("--output", default="", help="结果 JSON 输出路径（可选）")
    parser.add_argument("--label", default="d4_stress", help="报告标签")
    parser.add_argument("--dry-run", action="store_true", help="只打印配置与题目，不发请求")
    return parser.parse_args()


def load_queries(path: str) -> list[str]:
    if not path:
        return list(DEFAULT_QUERIES)
    file_path = Path(path)
    if not file_path.is_file():
        raise SystemExit(f"queries file not found: {file_path}")
    queries = []
    for raw in file_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            queries.append(line)
    if not queries:
        raise SystemExit(f"queries file is empty: {file_path}")
    return queries


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(p / 100.0 * len(ordered)) - 1)
    return ordered[index]


def run_one(base_url: str, endpoint: str, query: str, timeout: float) -> dict:
    url = base_url.rstrip("/") + endpoint
    payload = json.dumps({"query": query}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
        method="POST",
    )

    started = time.perf_counter()
    chunks: list[dict] = []
    error: str | None = None
    http_status: int | None = None

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            http_status = response.status
            for raw in response:
                line = raw.decode("utf-8", errors="ignore").strip()
                if not line.startswith("data:"):
                    continue
                body = line[len("data:"):].strip()
                if not body:
                    continue
                try:
                    chunk = json.loads(body)
                except json.JSONDecodeError:
                    continue
                chunks.append(chunk)
                if "error" in chunk:
                    error = str(chunk["error"])
    except urllib.error.HTTPError as exc:
        http_status = exc.code
        try:
            body = exc.read().decode("utf-8", errors="ignore")
            error = f"HTTP {exc.code}: {body[:300]}"
        except Exception:
            error = f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001 - 压测需要兜住网络/超时异常
        error = f"{type(exc).__name__}: {exc}"

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    stages = [str(item["stage"]) for item in chunks if "stage" in item]
    has_result = any("result" in item for item in chunks)
    has_message = any("message" in item for item in chunks)
    success = error is None and (has_result or has_message)

    return {
        "query": query,
        "success": success,
        "http_status": http_status,
        "latency_ms": round(elapsed_ms, 1),
        "stages": stages,
        "stage_count": len(stages),
        "has_result": has_result,
        "has_message": has_message,
        "error": error,
    }


def main() -> int:
    args = parse_args()
    if args.concurrency < 1:
        raise SystemExit("--concurrency must be >= 1")
    if args.requests < 1:
        raise SystemExit("--requests must be >= 1")

    queries = load_queries(args.queries_file)

    print("=" * 72)
    print("D4 Text2SQL stress test")
    print(f"  base_url     : {args.base_url}{args.endpoint}")
    print(f"  concurrency  : {args.concurrency}")
    print(f"  requests     : {args.requests}")
    print(f"  timeout(s)   : {args.timeout}")
    print(f"  success_rate : >= {args.min_success_rate:.0%}")
    print(f"  queries      : {len(queries)} ({'file' if args.queries_file else 'built-in dev set'})")
    print("=" * 72)

    if args.dry_run:
        for index, query in enumerate(queries, 1):
            print(f"  [{index}] {query}")
        print("dry-run: no request sent")
        return 0

    tasks = [queries[index % len(queries)] for index in range(args.requests)]
    results: list[dict] = []
    wall_started = time.perf_counter()

    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [pool.submit(run_one, args.base_url, args.endpoint, query, args.timeout) for query in tasks]
        for done, future in enumerate(as_completed(futures), 1):
            results.append(future.result())
            if done % max(1, args.requests // 10) == 0 or done == args.requests:
                print(f"  progress: {done}/{args.requests}")

    wall_seconds = time.perf_counter() - wall_started
    successes = [item for item in results if item["success"]]
    failures = [item for item in results if not item["success"]]
    latencies = [item["latency_ms"] for item in results]
    success_rate = len(successes) / len(results) if results else 0.0
    throughput = len(results) / wall_seconds if wall_seconds > 0 else 0.0

    per_query: dict[str, dict] = {}
    for item in results:
        bucket = per_query.setdefault(item["query"], {"count": 0, "success": 0, "latency_ms": []})
        bucket["count"] += 1
        bucket["success"] += 1 if item["success"] else 0
        bucket["latency_ms"].append(item["latency_ms"])

    stage_counts: dict[str, int] = {}
    for item in results:
        for stage in item["stages"]:
            stage_counts[stage] = stage_counts.get(stage, 0) + 1

    for bucket in per_query.values():
        bucket["avg_latency_ms"] = round(statistics.mean(bucket["latency_ms"]), 1)
        bucket["p95_latency_ms"] = percentile(bucket["latency_ms"], 95)
        del bucket["latency_ms"]

    report = {
        "label": args.label,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "config": {
            "base_url": args.base_url,
            "endpoint": args.endpoint,
            "concurrency": args.concurrency,
            "requests": args.requests,
            "timeout_s": args.timeout,
            "min_success_rate": args.min_success_rate,
            "queries_source": args.queries_file or "built-in-dev-set",
        },
        "metrics": {
            "total": len(results),
            "success": len(successes),
            "failure": len(failures),
            "success_rate": round(success_rate, 4),
            "wall_seconds": round(wall_seconds, 2),
            "throughput_rps": round(throughput, 2),
            "latency_ms": {
                "p50": percentile(latencies, 50),
                "p95": percentile(latencies, 95),
                "p99": percentile(latencies, 99),
                "max": max(latencies) if latencies else None,
                "mean": round(statistics.mean(latencies), 1) if latencies else None,
            },
            "stage_distribution": dict(sorted(stage_counts.items())),
        },
        "per_query": per_query,
        "errors": [
            {"query": item["query"], "error": (item["error"] or "")[:300]}
            for item in failures[:10]
        ],
    }

    print("-" * 72)
    print(f"success      : {len(successes)}/{len(results)} ({success_rate:.2%})")
    print(f"wall_time    : {wall_seconds:.2f}s")
    print(f"throughput   : {throughput:.2f} req/s")
    print(f"latency p50  : {report['metrics']['latency_ms']['p50']} ms")
    print(f"latency p95  : {report['metrics']['latency_ms']['p95']} ms")
    print(f"latency p99  : {report['metrics']['latency_ms']['p99']} ms")
    print(f"latency max  : {report['metrics']['latency_ms']['max']} ms")
    if failures:
        print("first errors :")
        for item in report["errors"]:
            print(f"  - {item['query']} -> {item['error']}")

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"report       : {output_path}")

    return 0 if success_rate >= args.min_success_rate else 1


if __name__ == "__main__":
    sys.exit(main())
