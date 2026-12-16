"""D0R2-3 复现脚本：纯社交寒暄被误判 clarify（期望 non_sql）。

主证据：“你好呀。”修复前判 clarify（应为 non_sql）；另含致谢 / 告别 / 自我介绍，
以及两条反向保护用例（模糊业务问句不得 non_sql、寒暄前缀 + 业务内容必须 answer）。

用法（代码目录下）：
    .venv\\Scripts\\python.exe eval\\repro_greeting.py --expect before
    .venv\\Scripts\\python.exe eval\\repro_greeting.py --expect after

判定：
- before：三条寒暄期望 clarify（缺陷复现），“你是谁呀”期望 non_sql（既有能力规则已覆盖），
          反向用例只要求“不为 non_sql”/“answer”
- after ：寒暄 / 致谢 / 告别 / 自我介绍一律 non_sql + message 非空 + 未执行 SQL；
          non_sql_kind 必须落在 greeting 或既有 capability（“你是谁”走能力规则）；
          反向用例同上（不得 non_sql，业务问句保持 answer）

实现复用 `eval/run_eval_C5.py` 的 `_run_turn`（内部 `_run_graph_turn`），与 C5 评测同一装配；
不读取 dataset/split，不触碰任何 holdout。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from eval.es_config import default_es_url  # noqa: E402

from elasticsearch import AsyncElasticsearch  # noqa: E402

from app.clients.embedding_client import embedding_client_manager  # noqa: E402
from app.clients.mysql_client import dw_client_manager, meta_client_manager  # noqa: E402
from app.clients.qdrant_client import qdrant_client_manager  # noqa: E402
from app.core.context import request_id_ctx_var  # noqa: E402
from app.repositories.es.value_es_repository import ValueESRepository  # noqa: E402
from app.repositories.qdrant.column_repository_qdrant import ColumnQdrantRepository  # noqa: E402
from app.repositories.qdrant.metric_repository_qdrant import MetricQdrantRepository  # noqa: E402

from eval.run_eval_C5 import _run_turn  # noqa: E402

DEFAULT_ES_URL = default_es_url()
DEFAULT_OUT_DIR = "eval/reports"
EXEC_STAGE = "执行SQL语句"

# mode：
#   social    —— 纯社交短句，after 必须 non_sql
#   not_non_sql —— 反向保护，两种 expect 都不得 non_sql
#   business  —— 寒暄前缀 + 业务内容，两种 expect 都必须 answer
CASES: list[dict[str, Any]] = [
    {
        "id": "repro_greeting_hello",
        "mode": "social",
        "mode_cn": "寒暄（主证据）",
        "question": "你好呀。",
        "before_behavior": "clarify",
        "allowed_kinds": ["greeting"],
    },
    {
        "id": "repro_greeting_thanks",
        "mode": "social",
        "mode_cn": "致谢",
        "question": "谢谢！",
        "before_behavior": "clarify",
        "allowed_kinds": ["greeting"],
    },
    {
        "id": "repro_greeting_bye",
        "mode": "social",
        "mode_cn": "告别",
        "question": "再见",
        "before_behavior": "clarify",
        "allowed_kinds": ["greeting"],
    },
    {
        "id": "repro_greeting_who",
        "mode": "social",
        "mode_cn": "自我介绍 / 身份",
        "question": "你是谁呀",
        "before_behavior": "non_sql",
        # 既有 capability 规则优先匹配“你是谁”，故两种 kind 都可接受
        "allowed_kinds": ["capability", "greeting"],
    },
    {
        "id": "repro_rev_vague",
        "mode": "not_non_sql",
        "mode_cn": "反向：模糊业务问句",
        "question": "最近怎么样",
    },
    {
        "id": "repro_rev_business",
        "mode": "business",
        "mode_cn": "反向：寒暄前缀 + 业务内容",
        "question": "你好，帮我查一下各品类销售额",
    },
]


def _resolve_path(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


async def _run_case(case: dict[str, Any], repos: dict[str, Any], timeout: float) -> dict[str, Any]:
    turn = {
        "user": case["question"],
        "expected_behavior": "answer",
        "gold_sql": None,
        "gold_tables": [],
        "result_snapshot": [],
        "clarification_hint": None,
        "no_data_reason": None,
        "default_assumption": None,
    }
    eval_case = {
        "id": case["id"],
        "case_type": "repro",
        "question": case["question"],
        "turns": None,
        "date_format_equivalence": False,
        "gold_tables": [],
    }
    print(f"  [{case['mode']}] {case['question']}", flush=True)
    result = await _run_turn(eval_case, turn, 1, case["question"], repos, timeout)

    executed = EXEC_STAGE in (result.get("stage_order") or [])
    non_sql_kind = result.get("non_sql_kind")
    print(f"    behavior={result.get('behavior')} non_sql_kind={non_sql_kind or '-'} "
          f"executed_sql={executed}", flush=True)
    print(f"    message={str(result.get('message') or '-')}", flush=True)
    print(f"    sql={str(result.get('sql') or '-')}", flush=True)
    print(f"    graph_error={result.get('graph_error') or '-'}", flush=True)

    return {
        "id": case["id"],
        "mode": case["mode"],
        "mode_cn": case["mode_cn"],
        "question": case["question"],
        "allowed_kinds": case.get("allowed_kinds") or [],
        "before_behavior": case.get("before_behavior"),
        "behavior": result.get("behavior"),
        "non_sql_kind": non_sql_kind,
        "message": str(result.get("message") or ""),
        "sql": str(result.get("sql") or ""),
        "executed_sql": executed,
        "stage_order": result.get("stage_order") or [],
        "graph_error": result.get("graph_error"),
    }


def _judge(case: dict[str, Any], expectation: str) -> list[str]:
    reasons: list[str] = []
    behavior = case["behavior"]
    mode = case["mode"]

    if mode == "not_non_sql":
        if behavior == "non_sql":
            reasons.append("反向用例被判 non_sql（寒暄规则越界）")
        return reasons

    if mode == "business":
        if behavior != "answer":
            reasons.append(f"behavior 期望 answer 实际 {behavior or '空'}")
        return reasons

    # mode == social
    if expectation == "before":
        expected = str(case.get("before_behavior") or "clarify")
        if behavior != expected:
            reasons.append(f"[before] behavior 期望 {expected} 实际 {behavior or '空'}")
        return reasons

    if behavior != "non_sql":
        reasons.append(f"behavior 期望 non_sql 实际 {behavior or '空'}")
    if not case["message"]:
        reasons.append("message 为空")
    if case["sql"]:
        reasons.append("期望 sql 为空，实际非空")
    if case["executed_sql"]:
        reasons.append("违规执行：期望不执行 SQL，实际已执行")
    allowed = list(case.get("allowed_kinds") or [])
    if allowed and case["non_sql_kind"] not in allowed:
        reasons.append(f"non_sql_kind 期望 ∈ {allowed} 实际 {case['non_sql_kind']}")
    return reasons


async def run(expectation: str, es_url: str, timeout: float, out_dir: str) -> int:
    request_id_ctx_var.set("d0_repro")
    qdrant_client_manager.init()
    embedding_client_manager.init()
    meta_client_manager.init()
    dw_client_manager.init()
    es_client = AsyncElasticsearch(hosts=[es_url])
    repos = {
        "metric_qdrant_repository": MetricQdrantRepository(qdrant_client_manager.client),
        "column_qdrant_repository": ColumnQdrantRepository(qdrant_client_manager.client),
        "value_es_repository": ValueESRepository(es_client),
        "embedding_client": embedding_client_manager.client,
    }

    started = datetime.now()
    results: list[dict[str, Any]] = []
    try:
        print(f"[D0R2-3 repro] --expect {expectation}，共 {len(CASES)} 条，ES={es_url}", flush=True)
        for case in CASES:
            try:
                result = await _run_case(case, repos, timeout)
            except Exception as exc:  # noqa: BLE001
                result = {
                    "id": case["id"], "mode": case["mode"], "mode_cn": case["mode_cn"],
                    "question": case["question"], "allowed_kinds": case.get("allowed_kinds") or [],
                    "before_behavior": case.get("before_behavior"),
                    "behavior": None, "non_sql_kind": None, "message": "", "sql": "",
                    "executed_sql": False, "stage_order": [],
                    "graph_error": f"{type(exc).__name__}: {exc}",
                }
            result["reasons"] = _judge(result, expectation)
            result["pass"] = not result["reasons"]
            results.append(result)
            print(f"    => {'PASS' if result['pass'] else 'FAIL'}"
                  + (f" reasons={result['reasons']}" if result["reasons"] else ""), flush=True)
    finally:
        try:
            await es_client.close()
        except Exception:  # noqa: BLE001
            pass
        for closer in (dw_client_manager.close, meta_client_manager.close,
                       qdrant_client_manager.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                pass

    finished = datetime.now()
    lines = [
        f"# D0R2-3 寒暄误判复现（expect={expectation}）",
        "",
        f"- 时间：{finished.strftime('%Y-%m-%d %H:%M:%S')}（耗时 "
        f"{round((finished - started).total_seconds(), 2)}s）",
        f"- 命令：`{' '.join(sys.argv)}`",
        f"- ES：`{es_url}`；holdout_run=false",
        "",
        "| id | 类型 | 问句 | behavior | non_sql_kind | executed_sql | 结论 | 说明 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        lines.append(
            f"| {item['id']} | {item['mode_cn']} | {item['question']} | "
            f"{item['behavior']} | {item['non_sql_kind'] or '-'} | "
            f"{'Y' if item['executed_sql'] else 'N'} | "
            f"{'pass' if item['pass'] else 'fail'} | {'；'.join(item['reasons']) or '-'} |"
        )
    lines += ["", "## 行为字段明细", ""]
    for item in results:
        lines.append(f"- `{item['id']}`（{item['question']}）")
        lines.append(f"  - behavior：{item['behavior']}")
        lines.append(f"  - non_sql_kind：{item['non_sql_kind'] or '-'}")
        lines.append(f"  - message：{item['message'] or '-'}")
        lines.append(f"  - sql：{item['sql'] or '-'}")
        lines.append(f"  - stage_order：{' → '.join(item['stage_order']) or '-'}")
        lines.append(f"  - graph_error：{item['graph_error'] or '-'}")
    lines.append("")

    out_path = _resolve_path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    stamp = finished.strftime("%Y%m%d_%H%M%S")
    md_path = out_path / f"repro_greeting_{expectation}_{stamp}.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print("", flush=True)
    passed = sum(1 for item in results if item["pass"])
    print(f"[D0R2-3 repro] 通过 {passed}/{len(results)}；报告 {md_path}", flush=True)
    return 0 if passed == len(results) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D0R2-3 寒暄被误判 clarify 复现脚本")
    parser.add_argument("--expect", choices=("before", "after"), default="before")
    parser.add_argument("--es-url", default=DEFAULT_ES_URL)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return asyncio.run(run(args.expect, args.es_url, args.timeout, args.out_dir))


if __name__ == "__main__":
    raise SystemExit(main())
