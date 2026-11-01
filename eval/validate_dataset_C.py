"""C 阶段数据集校验脚本。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/validate_dataset_C.py
    .venv/Scripts/python.exe eval/validate_dataset_C.py --dataset eval/dataset/nl2sql_C_120.jsonl

校验内容：
1. 120 条；原 Q001–Q050 全在且 question/category/gold/snapshot/notes 与源数据集一致；
   新增 C001–C070 无重复、无缺失。
2. 四类新题计数：vague 18 / ambiguous_column 17 / no_value 17 / multi_turn 18。
3. 行为字段合法；clarify 无 gold、有 hint；no_data 无 gold、有 reason 且取值确实不在库中；
   multi_turn turns≥2、每轮结构合法、最终轮 gold 镜像到顶层。
4. answer / default / correct_column / 多轮 answer 轮 gold SQL 可执行且非空；
   result_snapshot 与 gold 实际前 5 行一致（数值容差 0.01）。
5. date_format_equivalence 为 bool；语义等价函数可用且不放宽行/列数。
6. 输出分类统计与 PASS/FAIL；失败退出码 1。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.config.app_config import app_config  # noqa: E402
from eval.c_schema import BEHAVIORS, CASE_TYPES, equivalent_rows, equivalent_temporal  # noqa: E402
from eval.validate_dataset import (  # noqa: E402
    check_sql_text,
    compare_snapshot,
    load_dataset,
)

DEFAULT_DATASET = HERE / "dataset" / "nl2sql_C_120.jsonl"
SOURCE_DATASET = HERE / "dataset" / "nl2sql_dev_50.jsonl"

EXPECTED_TOTAL = 120
EXPECTED_CASE_TYPES = {
    "standard": 50,
    "vague": 18,
    "ambiguous_column": 17,
    "no_value": 17,
    "multi_turn": 18,
}
EXPECTED_NEW_COUNTS = {
    "vague": {"clarify": 10, "default": 8},
    "ambiguous_column": {"clarify": 9, "correct_column": 8},
    "no_value": {"no_data": 17},
    "multi_turn": None,  # 最终轮行为不固定，单独校验
}
VALID_CATEGORIES = (
    "single_table", "multi_join", "aggregation", "sorting", "time_filter",
    "nested_subquery", "none",
)
SQL_CATEGORIES = VALID_CATEGORIES[:-1]
REQUIRED_FIELDS = (
    "id", "case_type", "category", "question", "turns", "expected_behavior",
    "clarification_hint", "gold_sql", "gold_tables", "result_snapshot",
    "date_format_equivalence", "failure_type_gold", "notes", "no_data_reason",
)
RELATIVE_DATE_WORDS = ("今天", "昨天", "本周", "上周", "最近", "近30天", "本月", "上月", "今年", "去年")
QUOTED_VALUE_RE = re.compile(r"[“\"]([^”\"]+)[”\"]")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_structure(records: list[dict], source: list[dict]) -> tuple:
    errors: list[str] = []
    if len(records) != EXPECTED_TOTAL:
        errors.append(f"题目总数应为 {EXPECTED_TOTAL}，实际 {len(records)}")

    ids = [r.get("id") for r in records if isinstance(r, dict)]
    dup = sorted(i for i, c in Counter(ids).items() if c > 1)
    if dup:
        errors.append(f"id 重复: {dup}")

    by_id = {r.get("id"): r for r in records if isinstance(r, dict)}

    # 原 50 题必须全在且核心字段与源数据集一致
    source_by_id = {r["id"]: r for r in source}
    missing_q = [qid for qid in source_by_id if qid not in by_id]
    if missing_q:
        errors.append(f"缺少原 50 题: {missing_q}")
    for qid, src in source_by_id.items():
        cur = by_id.get(qid)
        if not cur:
            continue
        for key in ("question", "category", "gold_tables", "gold_sql", "result_snapshot", "notes"):
            if cur.get(key) != src.get(key):
                errors.append(f"{qid}: 与原数据集字段 {key} 不一致（原 50 题不得改动）")

    # 新题 C001–C070 必须齐全且无重复
    expected_new = {f"C{i:03d}" for i in range(1, 71)}
    actual_new = {i for i in by_id if isinstance(i, str) and i.startswith("C")}
    if actual_new != expected_new:
        missing = sorted(expected_new - actual_new)
        extra = sorted(actual_new - expected_new)
        if missing:
            errors.append(f"缺少新题: {missing}")
        if extra:
            errors.append(f"多余新题: {extra}")

    case_counts = Counter()
    behavior_counts = Counter()
    category_counts = Counter()
    date_equiv_ids = []

    for r in records:
        if not isinstance(r, dict):
            errors.append("存在非 JSON 对象的记录")
            continue
        rid = r.get("id", "<无 id>")
        missing = [f for f in REQUIRED_FIELDS if f not in r]
        if missing:
            errors.append(f"{rid}: 缺少字段 {missing}")
            continue

        if not re.match(r"^(Q\d{3}|C\d{3})$", str(rid)):
            errors.append(f"{rid}: id 不符合 Qnnn / Cnnn 格式")
        if not isinstance(r["question"], str) or not r["question"].strip():
            errors.append(f"{rid}: question 为空")
        if any(word in (r.get("question") or "") for word in RELATIVE_DATE_WORDS):
            errors.append(f"{rid}: question 含相对日期词，应改用 2025-01-01 至 2025-03-31 固定日期")

        ctype = r.get("case_type")
        if ctype not in CASE_TYPES:
            errors.append(f"{rid}: case_type 非法 {ctype!r}")
        else:
            case_counts[ctype] += 1

        category = r.get("category")
        if category not in VALID_CATEGORIES:
            errors.append(f"{rid}: category 非法 {category!r}")
        else:
            category_counts[category] += 1

        behavior = r.get("expected_behavior")
        if behavior not in BEHAVIORS:
            errors.append(f"{rid}: expected_behavior 非法 {behavior!r}")
        else:
            behavior_counts[behavior] += 1

        if not isinstance(r.get("date_format_equivalence"), bool):
            errors.append(f"{rid}: date_format_equivalence 必须为 bool")
        elif r["date_format_equivalence"]:
            date_equiv_ids.append(rid)

        if not isinstance(r.get("notes"), str) or not r["notes"].strip():
            errors.append(f"{rid}: notes 为空")
        if r.get("failure_type_gold") is not None and not isinstance(r["failure_type_gold"], str):
            errors.append(f"{rid}: failure_type_gold 必须为 null 或字符串")

        # 行为级字段校验
        if behavior == "clarify":
            if r.get("gold_sql") is not None:
                errors.append(f"{rid}: clarify 不应有 gold_sql")
            if not isinstance(r.get("clarification_hint"), str) or not r["clarification_hint"].strip():
                errors.append(f"{rid}: clarify 缺少 clarification_hint")
        elif behavior == "no_data":
            if r.get("gold_sql") is not None:
                errors.append(f"{rid}: no_data 不应有 gold_sql")
            if r.get("gold_tables"):
                errors.append(f"{rid}: no_data 的 gold_tables 应为空")
            if r.get("result_snapshot"):
                errors.append(f"{rid}: no_data 的 result_snapshot 应为空")
            if not isinstance(r.get("no_data_reason"), str) or not r["no_data_reason"].strip():
                errors.append(f"{rid}: no_data 缺少 no_data_reason")
        elif behavior in ("answer", "default", "correct_column"):
            if not isinstance(r.get("gold_sql"), str) or not r["gold_sql"].strip():
                errors.append(f"{rid}: {behavior} 缺少 gold_sql")
            if not isinstance(r.get("gold_tables"), list) or not r["gold_tables"]:
                errors.append(f"{rid}: {behavior} 的 gold_tables 必须非空")
            if not isinstance(r.get("result_snapshot"), list) or not r["result_snapshot"]:
                errors.append(f"{rid}: {behavior} 的 result_snapshot 必须非空")
            if behavior == "default" and "默认依据" not in (r.get("notes") or ""):
                errors.append(f"{rid}: default 的 notes 必须写“默认依据：…”")

        if behavior in ("answer", "default", "correct_column") and isinstance(r.get("gold_sql"), str):
            for msg in check_sql_text(r["gold_sql"]):
                errors.append(f"{rid}: {msg}")

        # 多轮结构
        if ctype == "multi_turn":
            turns = r.get("turns")
            if not isinstance(turns, list) or len(turns) < 2:
                errors.append(f"{rid}: multi_turn 的 turns 必须为 ≥2 的数组")
                continue
            for idx, t in enumerate(turns, start=1):
                if not isinstance(t, dict):
                    errors.append(f"{rid}: 第 {idx} 轮不是对象")
                    continue
                if not isinstance(t.get("user"), str) or not t["user"].strip():
                    errors.append(f"{rid}: 第 {idx} 轮 user 为空")
                t_behavior = t.get("expected_behavior")
                if t_behavior not in BEHAVIORS:
                    errors.append(f"{rid}: 第 {idx} 轮 expected_behavior 非法 {t_behavior!r}")
                if t_behavior == "clarify":
                    if t.get("gold_sql") is not None:
                        errors.append(f"{rid}: 第 {idx} 轮 clarify 不应有 gold_sql")
                    if not isinstance(t.get("clarification_hint"), str) or not t["clarification_hint"].strip():
                        errors.append(f"{rid}: 第 {idx} 轮 clarify 缺少 clarification_hint")
                elif t_behavior == "answer":
                    if not isinstance(t.get("gold_sql"), str) or not t["gold_sql"].strip():
                        errors.append(f"{rid}: 第 {idx} 轮 answer 缺少 gold_sql")
                    if not isinstance(t.get("gold_tables"), list) or not t["gold_tables"]:
                        errors.append(f"{rid}: 第 {idx} 轮 answer 的 gold_tables 必须非空")
                    if not isinstance(t.get("result_snapshot"), list) or not t["result_snapshot"]:
                        errors.append(f"{rid}: 第 {idx} 轮 answer 的 result_snapshot 必须非空")
                    if isinstance(t.get("gold_sql"), str):
                        for msg in check_sql_text(t["gold_sql"]):
                            errors.append(f"{rid} 第 {idx} 轮: {msg}")
                else:
                    errors.append(f"{rid}: 第 {idx} 轮不应使用 behavior={t_behavior!r}（多轮仅 answer/clarify）")

            final = turns[-1] if turns else {}
            if final.get("expected_behavior") != r.get("expected_behavior"):
                errors.append(f"{rid}: 顶层 expected_behavior 未镜像最终轮")
            for key in ("gold_sql", "gold_tables", "result_snapshot"):
                if r.get(key) != final.get(key):
                    errors.append(f"{rid}: 顶层 {key} 未镜像最终轮")
            if r.get("question") != (turns[0].get("user") if turns else None):
                errors.append(f"{rid}: 顶层 question 应为 Turn1 的 user 文本")
        elif r.get("turns") is not None:
            errors.append(f"{rid}: 非 multi_turn 题 turns 必须为 null")

        if ctype == "standard":
            if behavior != "answer":
                errors.append(f"{rid}: standard 题 expected_behavior 必须为 answer")
            if r.get("failure_type_gold") is not None and rid != "Q022":
                errors.append(f"{rid}: 原 50 题仅 Q022 可标注 failure_type_gold")

    # 四类计数
    for ctype, expected in EXPECTED_CASE_TYPES.items():
        actual = case_counts.get(ctype, 0)
        if actual != expected:
            errors.append(f"case_type={ctype} 数量应为 {expected}，实际 {actual}")

    # 新题行为细分
    new_records = [r for r in records if isinstance(r.get("id"), str) and r["id"].startswith("C")]
    new_behavior = Counter((r.get("case_type"), r.get("expected_behavior")) for r in new_records)
    for ctype, expected_map in EXPECTED_NEW_COUNTS.items():
        if expected_map is None:
            continue
        for behavior, expected in expected_map.items():
            actual = new_behavior.get((ctype, behavior), 0)
            if actual != expected:
                errors.append(f"{ctype}/{behavior} 数量应为 {expected}，实际 {actual}")

    # 多轮：Turn1 clarify 至少 6 题
    mt_turn1_clarify = [
        r["id"] for r in new_records
        if r.get("case_type") == "multi_turn" and (r.get("turns") or [{}])[0].get("expected_behavior") == "clarify"
    ]
    if len(mt_turn1_clarify) < 6:
        errors.append(f"多轮 Turn1 clarify 应至少 6 题，实际 {len(mt_turn1_clarify)}")

    # 原 50 题日期格式白名单
    original_equiv = sorted(i for i in date_equiv_ids if i.startswith("Q"))
    if original_equiv != ["Q011", "Q022", "Q041"]:
        errors.append(f"原 50 题 date_format_equivalence 应仅 Q011/Q022/Q041，实际 {original_equiv}")
    if by_id.get("Q022", {}).get("failure_type_gold") != "date_format":
        errors.append("Q022 的 failure_type_gold 应为 date_format")

    return errors, case_counts, behavior_counts, category_counts, date_equiv_ids


def check_semantic_helper() -> list[str]:
    errors = []
    if not equivalent_temporal(1, "2025-01")[0]:
        errors.append("equivalent_temporal: 月份 1 与 '2025-01' 应等价")
    if equivalent_temporal(1, 2)[0]:
        errors.append("equivalent_temporal: 月份 1 与 2 不应等价")
    if not equivalent_temporal(20250101, "2025-01-01")[0]:
        errors.append("equivalent_temporal: 20250101 与 '2025-01-01' 应等价")
    if equivalent_temporal(20250101, 20250102)[0]:
        errors.append("equivalent_temporal: 不同日期不应等价")
    if equivalent_rows([{"月份": 1}], [{"月份": "2025-01"}], False):
        errors.append("equivalent_rows: 未标记 date_format 时不得启用语义等价")
    if not equivalent_rows([{"月份": 1}], [{"月份": "2025-01"}], True):
        errors.append("equivalent_rows: 标记 date_format 时月份应语义等价")
    if equivalent_rows([{"a": 1}, {"a": 2}], [{"a": 1}], True):
        errors.append("equivalent_rows: 行数不同不得等价")
    if equivalent_rows([{"a": 1, "b": 2}], [{"a": 1}], True):
        errors.append("equivalent_rows: 列数不同不得等价")
    return errors


async def check_absent_values(records: list[dict], conn) -> list[str]:
    errors: list[str] = []
    dims = {}
    for key, sql in {
        "brand": "SELECT DISTINCT brand AS v FROM dim_product",
        "category": "SELECT DISTINCT category AS v FROM dim_product",
        "province": "SELECT DISTINCT province AS v FROM dim_region",
        "region_name": "SELECT DISTINCT region_name AS v FROM dim_region",
        "member_level": "SELECT DISTINCT member_level AS v FROM dim_customer",
        "product_name": "SELECT DISTINCT product_name AS v FROM dim_product",
    }.items():
        result = await conn.execute(text(sql))
        dims[key] = {str(m["v"]) for m in result.mappings().fetchall()}
    all_values = set().union(*dims.values())

    for r in records:
        if r.get("expected_behavior") != "no_data":
            continue
        reason = r.get("no_data_reason") or ""
        quoted = QUOTED_VALUE_RE.findall(reason)
        if not quoted:
            errors.append(f"{r['id']}: no_data_reason 未用引号写出缺失值")
            continue
        for value in quoted:
            if value in all_values:
                errors.append(f"{r['id']}: no_data 声明的缺失值 {value!r} 实际存在于维表")
    return errors


async def run_exec_checks(records: list[dict]) -> list[str]:
    errors: list[str] = []
    db = app_config.db_dw
    url = (
        f"mysql+asyncmy://{db.user}:{db.password}@{db.host}:{db.port}/{db.database}"
        "?charset=utf8mb4"
    )
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            errors.extend(await check_absent_values(records, conn))

            for r in records:
                rid = r.get("id", "<无 id>")
                behavior = r.get("expected_behavior")
                if r.get("case_type") == "multi_turn":
                    for idx, t in enumerate(r.get("turns") or [], start=1):
                        if t.get("expected_behavior") != "answer":
                            continue
                        sql = t.get("gold_sql")
                        if not isinstance(sql, str) or not sql.strip():
                            continue
                        try:
                            result = await conn.execute(text(sql))
                            rows = [dict(m) for m in result.mappings().fetchall()]
                        except Exception as e:  # noqa: BLE001
                            errors.append(f"{rid} 第 {idx} 轮: gold_sql 执行失败 {type(e).__name__}: {e}")
                            continue
                        if not rows:
                            errors.append(f"{rid} 第 {idx} 轮: gold_sql 返回空结果集")
                            continue
                        errors.extend(compare_snapshot(rid, t.get("result_snapshot", []), rows))
                    continue

                if behavior not in ("answer", "default", "correct_column"):
                    continue
                sql = r.get("gold_sql")
                if not isinstance(sql, str) or not sql.strip():
                    continue
                try:
                    result = await conn.execute(text(sql))
                    rows = [dict(m) for m in result.mappings().fetchall()]
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{rid}: gold_sql 执行失败 {type(e).__name__}: {e}")
                    continue
                if not rows:
                    errors.append(f"{rid}: gold_sql 返回空结果集")
                    continue
                errors.extend(compare_snapshot(rid, r.get("result_snapshot", []), rows))
    finally:
        await engine.dispose()
    return errors


def print_summary(records, case_counts, behavior_counts, category_counts, date_equiv_ids) -> None:
    print(f"总题数: {len(records)}")
    print("case_type 计数:")
    for ctype in CASE_TYPES:
        print(f"  {ctype:<18} {case_counts.get(ctype, 0)}  (期望 {EXPECTED_CASE_TYPES[ctype]})")
    print("behavior 计数:")
    for behavior in BEHAVIORS:
        print(f"  {behavior:<14} {behavior_counts.get(behavior, 0)}")
    print("category 计数:")
    for cat in VALID_CATEGORIES:
        print(f"  {cat:<16} {category_counts.get(cat, 0)}")
    print("date_format_equivalence=true:", " ".join(date_equiv_ids))


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 C 阶段 NL2SQL 评测集")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    args = parser.parse_args()

    dataset_path = args.dataset if args.dataset.is_absolute() else (Path.cwd() / args.dataset)
    dataset_path = dataset_path.resolve()

    print(f"数据集: {dataset_path}")
    if not dataset_path.exists():
        print(f"[FAIL] 文件不存在: {dataset_path}")
        return 1

    records, load_errors = load_dataset(dataset_path)
    source, source_errors = load_dataset(SOURCE_DATASET)
    errors = list(load_errors) + [f"源数据集: {e}" for e in source_errors]

    structure = validate_structure(records, source)
    if len(structure) == 5:
        errors.extend(structure[0])
        case_counts, behavior_counts, category_counts, date_equiv_ids = structure[1:]
    else:
        errors.append("内部错误：结构校验返回值异常")
        case_counts, behavior_counts, category_counts, date_equiv_ids = Counter(), Counter(), Counter(), []

    errors.extend(check_semantic_helper())
    if records:
        errors.extend(asyncio.run(run_exec_checks(records)))

    print("-" * 60)
    print_summary(records, case_counts, behavior_counts, category_counts, date_equiv_ids)
    print("-" * 60)
    print(f"数据集 sha256: {sha256_file(dataset_path)}")

    if errors:
        print(f"[FAIL] 共 {len(errors)} 个问题:")
        for e in errors:
            print(f"  - {e}")
        return 1

    print("[PASS] C 数据集校验通过：120 条、四类计数、行为字段、gold 可执行性与快照一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
