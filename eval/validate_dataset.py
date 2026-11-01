"""NL2SQL 评测集校验脚本。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/validate_dataset.py
    .venv/Scripts/python.exe eval/validate_dataset.py --dataset eval/dataset/xxx.jsonl

校验内容：
1. JSONL 每行可解析、字段齐全、id 唯一、category 合法且数量为 9/9/9/8/8/7、共 50 条
2. gold_sql 为单条只读 SELECT/WITH，无写操作关键字、无时间函数、无多语句
3. gold_sql 可执行且返回行数 > 0
4. 含 LIMIT 的 SQL 必须带 ORDER BY 且至少两个排序键（tie-breaker）
5. result_snapshot 与 gold_sql 实际返回的前 5 行一致（数值容差 0.01，字符串去空格）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.config.app_config import app_config  # noqa: E402

REQUIRED_FIELDS = ("id", "question", "category", "gold_tables", "gold_sql", "result_snapshot", "notes")
VALID_CATEGORIES = ("single_table", "multi_join", "aggregation", "sorting", "time_filter", "nested_subquery")
EXPECTED_COUNTS = {
    "single_table": 9,
    "multi_join": 9,
    "aggregation": 9,
    "sorting": 8,
    "time_filter": 8,
    "nested_subquery": 7,
}
EXPECTED_TOTAL = 50

WRITE_KEYWORDS = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|GRANT|REVOKE)\b", re.I)
TIME_FUNCTIONS = re.compile(
    r"\b(NOW|CURDATE|CURRENT_DATE|CURRENT_TIMESTAMP|CURTIME|CURRENT_TIME|"
    r"LOCALTIME|LOCALTIMESTAMP|SYSDATE|UTC_TIMESTAMP)\b",
    re.I,
)
DML_CHECK_STRIP = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`", re.S)
LIMIT_RE = re.compile(r"\bLIMIT\b", re.I)


def numeric(v) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


def cell_equal(expected, actual) -> bool:
    if numeric(expected) and numeric(actual):
        return abs(float(expected) - float(actual)) <= 0.01
    if isinstance(expected, str) and isinstance(actual, str):
        return expected.strip() == actual.strip()
    return expected == actual


def normalize_cell(v):
    if isinstance(v, Decimal):
        return float(round(v, 2))
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, str):
        return v.strip()
    return v


def normalize_row(row: dict) -> dict:
    return {k: normalize_cell(v) for k, v in row.items()}


def strip_literals(sql: str) -> str:
    """去掉字符串/反引号字面量，避免关键字误判。"""
    return DML_CHECK_STRIP.sub("''", sql)


def split_top_level(expr: str) -> list[str]:
    """按顶层逗号切分表达式（忽略括号内逗号）。"""
    parts, depth, buf = [], 0, []
    for ch in expr:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf).strip())
    return parts


def order_by_keys(sql: str) -> list[str]:
    plain = strip_literals(sql)
    m = re.search(r"\bORDER\s+BY\b", plain, re.I)
    if not m:
        return []
    tail = plain[m.end():]
    limit_match = re.search(r"\bLIMIT\b", tail, re.I)
    if limit_match:
        tail = tail[: limit_match.start()]
    return split_top_level(tail)


def check_sql_text(sql: str) -> list[str]:
    errors = []
    stripped = sql.strip()
    if not re.match(r"^(SELECT|WITH)\b", stripped, re.I):
        errors.append("gold_sql 必须以 SELECT 或 WITH 开头")

    plain = strip_literals(stripped)
    if WRITE_KEYWORDS.search(plain):
        errors.append(f"gold_sql 含写操作/DDL 关键字: {WRITE_KEYWORDS.search(plain).group(0)}")
    if TIME_FUNCTIONS.search(plain):
        errors.append(f"gold_sql 含时间函数: {TIME_FUNCTIONS.search(plain).group(0)}")

    body = plain.rstrip().rstrip(";")
    if ";" in body:
        errors.append("gold_sql 含多条语句（分号）")

    if LIMIT_RE.search(plain):
        keys = order_by_keys(stripped)
        if not keys:
            errors.append("含 LIMIT 但缺少 ORDER BY")
        elif len(keys) < 2:
            errors.append(f"含 LIMIT 但 ORDER BY 排序键不足 2 个（当前 {len(keys)} 个）")
    return errors


def load_dataset(path: Path) -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        errors.append("数据集文件含 UTF-8 BOM，应为无 BOM 的 UTF-8")

    records = []
    text_data = raw.decode("utf-8-sig")
    for lineno, line in enumerate(text_data.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as e:
            errors.append(f"第 {lineno} 行 JSON 解析失败: {e}")
    return records, errors


def validate_structure(records: list[dict]) -> list[str]:
    errors: list[str] = []
    if len(records) != EXPECTED_TOTAL:
        errors.append(f"题目总数应为 {EXPECTED_TOTAL}，实际 {len(records)}")

    ids = [r.get("id") for r in records if isinstance(r, dict)]
    dup = [i for i, c in Counter(ids).items() if c > 1]
    if dup:
        errors.append(f"id 重复: {dup}")

    categories = Counter()
    for r in records:
        if not isinstance(r, dict):
            errors.append("存在非 JSON 对象的记录")
            continue
        rid = r.get("id", "<无 id>")
        missing = [f for f in REQUIRED_FIELDS if f not in r]
        if missing:
            errors.append(f"{rid}: 缺少字段 {missing}")
            continue
        if not isinstance(r["id"], str) or not re.match(r"^Q\d{3}$", r["id"]):
            errors.append(f"{rid}: id 不符合 Qnnn 格式")
        if not isinstance(r["question"], str) or not r["question"].strip():
            errors.append(f"{rid}: question 为空")
        if r["category"] not in VALID_CATEGORIES:
            errors.append(f"{rid}: category 非法 {r['category']!r}")
        else:
            categories[r["category"]] += 1
        if not isinstance(r["gold_tables"], list) or not r["gold_tables"]:
            errors.append(f"{rid}: gold_tables 必须为非空数组")
        elif len(set(r["gold_tables"])) != len(r["gold_tables"]):
            errors.append(f"{rid}: gold_tables 存在重复表")
        if not isinstance(r["gold_sql"], str) or not r["gold_sql"].strip():
            errors.append(f"{rid}: gold_sql 为空")
        if not isinstance(r["result_snapshot"], list) or not r["result_snapshot"]:
            errors.append(f"{rid}: result_snapshot 必须为非空数组")
        if not isinstance(r["notes"], str) or not r["notes"].strip():
            errors.append(f"{rid}: notes 为空")

        if isinstance(r["gold_sql"], str):
            for msg in check_sql_text(r["gold_sql"]):
                errors.append(f"{rid}: {msg}")

    for cat, expected in EXPECTED_COUNTS.items():
        actual = categories.get(cat, 0)
        if actual != expected:
            errors.append(f"category={cat} 数量应为 {expected}，实际 {actual}")
    return errors


def compare_snapshot(rid: str, expected_rows: list, actual_rows: list) -> list[str]:
    errors = []
    if not isinstance(expected_rows, list) or not expected_rows:
        return [f"{rid}: result_snapshot 为空"]
    if len(expected_rows) > 5:
        errors.append(f"{rid}: result_snapshot 超过 5 行")
    if not actual_rows:
        errors.append(f"{rid}: gold_sql 返回空结果集")
        return errors

    expected = expected_rows[:5]
    actual = [normalize_row(r) for r in actual_rows[:5]]
    if len(expected) != len(actual):
        errors.append(f"{rid}: result_snapshot 行数 {len(expected)} 与实际前 5 行 {len(actual)} 不一致")
        return errors

    for idx, (exp, act) in enumerate(zip(expected, actual), start=1):
        if not isinstance(exp, dict):
            errors.append(f"{rid}: result_snapshot 第 {idx} 行不是对象")
            continue
        if list(exp.keys()) != list(act.keys()):
            errors.append(
                f"{rid}: 第 {idx} 行列名不一致 expected={list(exp.keys())} actual={list(act.keys())}"
            )
            continue
        for col, exp_val in exp.items():
            if not cell_equal(exp_val, act[col]):
                errors.append(
                    f"{rid}: 第 {idx} 行 {col} 不一致 expected={exp_val!r} actual={act[col]!r}"
                )
    return errors


async def run_checks(records: list[dict]) -> tuple[list[str], list[int]]:
    errors: list[str] = []
    row_counts: list[int] = []

    db = app_config.db_dw
    url = (
        f"mysql+asyncmy://{db.user}:{db.password}@{db.host}:{db.port}/{db.database}"
        "?charset=utf8mb4"
    )
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            for r in records:
                rid = r.get("id", "<无 id>")
                try:
                    result = await conn.execute(text(r["gold_sql"]))
                    rows = [dict(m) for m in result.mappings().fetchall()]
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{rid}: gold_sql 执行失败 {type(e).__name__}: {e}")
                    continue

                row_counts.append(len(rows))
                if not rows:
                    errors.append(f"{rid}: gold_sql 返回空结果集")
                    continue
                errors.extend(compare_snapshot(rid, r.get("result_snapshot", []), rows))
    finally:
        await engine.dispose()
    return errors, row_counts


def print_summary(records: list[dict], row_counts: list[int]) -> None:
    print(f"总题数: {len(records)}")
    cats = Counter(r.get("category") for r in records if isinstance(r, dict))
    print("六类计数:")
    for cat in VALID_CATEGORIES:
        print(f"  {cat:<16} {cats.get(cat, 0)}  (期望 {EXPECTED_COUNTS[cat]})")

    table_counter = Counter()
    combos = Counter()
    for r in records:
        tables = r.get("gold_tables") or []
        table_counter.update(tables)
        combos.update([" + ".join(tables)])
    print("gold_tables 表级出现次数:")
    for t, c in sorted(table_counter.items(), key=lambda x: (-x[1], x[0])):
        print(f"  {t:<14} {c}")
    print("gold_tables 组合分布:")
    for combo, c in sorted(combos.items(), key=lambda x: (-x[1], x[0])):
        print(f"  {combo:<45} {c}")

    if row_counts:
        print(
            "结果行数: min={} max={} median={}".format(
                min(row_counts), max(row_counts), statistics.median(row_counts)
            )
        )
    else:
        print("结果行数: 无成功执行的 SQL")


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 NL2SQL 评测集")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=HERE / "dataset" / "nl2sql_dev_50.jsonl",
        help="数据集 JSONL 路径",
    )
    args = parser.parse_args()
    dataset_path = args.dataset if args.dataset.is_absolute() else (Path.cwd() / args.dataset)
    dataset_path = dataset_path.resolve()

    print(f"数据集: {dataset_path}")
    if not dataset_path.exists():
        print(f"[FAIL] 文件不存在: {dataset_path}")
        return 1

    records, load_errors = load_dataset(dataset_path)
    errors = list(load_errors)
    errors.extend(validate_structure(records))

    row_counts: list[int] = []
    if records:
        exec_errors, row_counts = asyncio.run(run_checks(records))
        errors.extend(exec_errors)

    print("-" * 60)
    print_summary(records, row_counts)
    print("-" * 60)

    if errors:
        print(f"[FAIL] 共 {len(errors)} 个问题:")
        for e in errors:
            print(f"  - {e}")
        return 1

    print("[PASS] 全部校验通过：50 条数据、6 类数量、SQL 合法性、非空结果与快照均一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
