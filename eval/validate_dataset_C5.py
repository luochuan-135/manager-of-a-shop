"""C5 行为层评测集校验脚本。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/validate_dataset_C5.py

校验内容：
1. 90 条：30 道 Q 回归子集 + C5B001–C5B060；四类新题各 15 题。
2. 回归子集题号固定且与 C 源数据集 question/category/gold/snapshot 一致；
   禁止出现 B5 holdout20 / C4 holdout40 题号（从冻结 split 文件动态读取）。
3. regression / default 的 gold SQL 可执行且非空，result_snapshot 与实际前 5 行一致。
4. clarify / no_data / non_sql 单轮题不得有 gold SQL；no_data 的 value_probe
   必须在对应维表列中确实不存在（实际查库）。
5. default_assumption / clarification_hint / no_sql_kind 等行为字段非空；
   多轮 turns≥2、每轮行为合法、Turn1 行为等于 case_type、最终轮为 answer，
   顶层 gold/behavior 镜像最终轮（多轮顶层 gold 不受单轮“无 gold”规则约束）。
6. 题目不得出现真实表名/列名，不得使用相对日期词。
7. 输出分类计数与 PASS/FAIL；失败退出码 1。

口径见 `eval/C_ANNOTATION_SPEC.md` 与 C5 spec；本脚本只做静态/DB 校验，不运行模型评测。
"""

from __future__ import annotations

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
from eval.validate_dataset import check_sql_text, compare_snapshot, load_dataset  # noqa: E402

DEFAULT_DATASET = HERE / "dataset" / "nl2sql_C5.jsonl"
C_DATASET = HERE / "dataset" / "nl2sql_C_120.jsonl"
B_SPLIT = HERE / "split_dev30_holdout20.json"
C_SPLIT = HERE / "split_C_dev80_holdout40.json"

EXPECTED_TOTAL = 90
REGRESSION_IDS = [
    "Q002", "Q003", "Q004", "Q006", "Q007", "Q008", "Q011", "Q012", "Q015", "Q016",
    "Q017", "Q018", "Q020", "Q021", "Q023", "Q024", "Q025", "Q027", "Q030", "Q031",
    "Q032", "Q033", "Q037", "Q038", "Q041", "Q042", "Q044", "Q046", "Q048", "Q049",
]
NEW_IDS = [f"C5B{i:03d}" for i in range(1, 61)]
CASE_TYPES = ("regression", "default", "clarify", "no_data", "non_sql")
EXPECTED_CASE_COUNTS = {"regression": 30, "default": 15, "clarify": 15, "no_data": 15, "non_sql": 15}
REQUIRED_FIELDS = (
    "id", "case_type", "category", "question", "turns", "expected_behavior",
    "clarification_hint", "no_data_reason", "value_probe", "default_assumption",
    "non_sql_kind", "gold_sql", "gold_tables", "result_snapshot",
    "date_format_equivalence", "failure_type_gold", "regression_only", "notes",
)
SQL_CATEGORIES = (
    "single_table", "multi_join", "aggregation", "sorting", "time_filter", "nested_subquery",
)
VALID_CATEGORIES = SQL_CATEGORIES + ("none",)
RELATIVE_DATE_WORDS = ("今天", "昨天", "本周", "上周", "最近", "近30天", "本月", "上月", "今年", "去年")
REAL_NAME_TOKENS = (
    "fact_order", "dim_customer", "dim_product", "dim_region", "dim_date",
    "date_id", "order_amount", "order_quantity", "customer_id", "product_id", "region_id",
)
DIM_QUERIES = {
    "brand": "SELECT DISTINCT brand AS v FROM dim_product",
    "category": "SELECT DISTINCT category AS v FROM dim_product",
    "product_name": "SELECT DISTINCT product_name AS v FROM dim_product",
    "member_level": "SELECT DISTINCT member_level AS v FROM dim_customer",
    "customer_name": "SELECT DISTINCT customer_name AS v FROM dim_customer",
    "gender": "SELECT DISTINCT gender AS v FROM dim_customer",
    "province": "SELECT DISTINCT province AS v FROM dim_region",
    "region_name": "SELECT DISTINCT region_name AS v FROM dim_region",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"[FAIL] 缺少冻结文件: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def forbidden_ids() -> set[str]:
    b5 = set(load_json(B_SPLIT).get("holdout") or [])
    c4 = set(load_json(C_SPLIT).get("holdout") or [])
    return b5 | c4


def check_structure(records: list[dict], source: dict, forbidden: set[str]) -> tuple[list[str], dict]:
    errors: list[str] = []
    by_id = {}
    for r in records:
        rid = r.get("id")
        if not isinstance(rid, str):
            errors.append(f"存在非法 id: {rid!r}")
            continue
        if rid in by_id:
            errors.append(f"id 重复: {rid}")
        by_id[rid] = r

    if len(records) != EXPECTED_TOTAL:
        errors.append(f"总题数应为 {EXPECTED_TOTAL}，实际 {len(records)}")

    expected_ids = set(REGRESSION_IDS) | set(NEW_IDS)
    missing = sorted(expected_ids - set(by_id))
    extra = sorted(set(by_id) - expected_ids)
    if missing:
        errors.append(f"缺少题号: {missing}")
    if extra:
        errors.append(f"多余题号: {extra}")

    leaked = sorted(set(by_id) & forbidden)
    if leaked:
        errors.append(f"出现 B5 holdout20 / C4 holdout40 题号: {leaked}")

    case_counts = Counter()
    behavior_counts = Counter()
    multi_turn_ids = []

    for r in records:
        rid = r.get("id", "<无 id>")
        missing_fields = [f for f in REQUIRED_FIELDS if f not in r]
        if missing_fields:
            errors.append(f"{rid}: 缺少字段 {missing_fields}")
            continue

        if not re.match(r"^(Q\d{3}|C5B\d{3})$", str(rid)):
            errors.append(f"{rid}: id 不符合 Qnnn / C5Bnnn 格式")
        question = r.get("question")
        if not isinstance(question, str) or not question.strip():
            errors.append(f"{rid}: question 为空")
        else:
            if any(w in question for w in RELATIVE_DATE_WORDS):
                errors.append(f"{rid}: question 含相对日期词，应使用 2025-01-01 至 2025-03-31 固定区间")
            for token in REAL_NAME_TOKENS:
                if token in question:
                    errors.append(f"{rid}: question 出现真实表名/列名 {token!r}")

        ctype = r.get("case_type")
        if ctype not in CASE_TYPES:
            errors.append(f"{rid}: case_type 非法 {ctype!r}")
        else:
            case_counts[ctype] += 1

        category = r.get("category")
        if category not in VALID_CATEGORIES:
            errors.append(f"{rid}: category 非法 {category!r}")
        if ctype in ("regression", "default", "clarify") and category not in SQL_CATEGORIES:
            errors.append(f"{rid}: {ctype} 的 category 必须为六类之一，实际 {category!r}")

        behavior = r.get("expected_behavior")
        if behavior not in ("answer", "default", "clarify", "no_data", "non_sql"):
            errors.append(f"{rid}: expected_behavior 非法 {behavior!r}")
        else:
            behavior_counts[behavior] += 1

        if not isinstance(r.get("date_format_equivalence"), bool):
            errors.append(f"{rid}: date_format_equivalence 必须为 bool")
        if r.get("failure_type_gold") is not None and not isinstance(r["failure_type_gold"], str):
            errors.append(f"{rid}: failure_type_gold 必须为 null 或字符串")
        if not isinstance(r.get("notes"), str) or not r["notes"].strip():
            errors.append(f"{rid}: notes 为空")
        if not isinstance(r.get("regression_only"), bool):
            errors.append(f"{rid}: regression_only 必须为 bool")

        if r.get("turns"):
            multi_turn_ids.append(rid)
            errors.extend(check_multi_turn(r))
            continue

        if r.get("turns") is not None:
            errors.append(f"{rid}: 单轮题 turns 必须为 null")

        if ctype == "regression":
            src = source.get(rid)
            if not src:
                errors.append(f"{rid}: C 源数据集中不存在该题")
            else:
                for key in ("question", "category", "gold_tables", "gold_sql", "result_snapshot"):
                    if r.get(key) != src.get(key):
                        errors.append(f"{rid}: 与 C 源数据集字段 {key} 不一致")
            if behavior != "answer":
                errors.append(f"{rid}: regression 的 expected_behavior 必须为 answer")
            if r.get("regression_only") is not True:
                errors.append(f"{rid}: regression 必须 regression_only=true")
            for mark in ("已用于 C3 调参", "仅 dev 回归"):
                if mark not in (r.get("notes") or ""):
                    errors.append(f"{rid}: regression notes 缺少“{mark}”说明")
            expected_eq = rid in ("Q011", "Q041")
            if r.get("date_format_equivalence") != expected_eq:
                errors.append(f"{rid}: date_format_equivalence 应为 {expected_eq}")
            errors.extend(check_gold(rid, r, "answer"))
        else:
            if r.get("regression_only") is not False:
                errors.append(f"{rid}: 新题必须 regression_only=false")
            if ctype == "default":
                if behavior != "default":
                    errors.append(f"{rid}: default 的 expected_behavior 必须为 default")
                if not isinstance(r.get("default_assumption"), str) or not r["default_assumption"].strip():
                    errors.append(f"{rid}: default 缺少 default_assumption")
                errors.extend(check_gold(rid, r, "default"))
            elif ctype == "clarify":
                if behavior != "clarify":
                    errors.append(f"{rid}: clarify 的 expected_behavior 必须为 clarify")
                if not isinstance(r.get("clarification_hint"), str) or not r["clarification_hint"].strip():
                    errors.append(f"{rid}: clarify 缺少 clarification_hint")
                errors.extend(check_no_gold(rid, r))
            elif ctype == "no_data":
                if behavior != "no_data":
                    errors.append(f"{rid}: no_data 的 expected_behavior 必须为 no_data")
                if not isinstance(r.get("no_data_reason"), str) or not r["no_data_reason"].strip():
                    errors.append(f"{rid}: no_data 缺少 no_data_reason")
                probe = r.get("value_probe")
                if not isinstance(probe, dict) or not probe.get("column_hint") or not probe.get("value"):
                    errors.append(f"{rid}: no_data 缺少合法的 value_probe")
                errors.extend(check_no_gold(rid, r))
            elif ctype == "non_sql":
                if behavior != "non_sql":
                    errors.append(f"{rid}: non_sql 的 expected_behavior 必须为 non_sql")
                if not isinstance(r.get("non_sql_kind"), str) or not r["non_sql_kind"].strip():
                    errors.append(f"{rid}: non_sql 缺少 non_sql_kind")
                errors.extend(check_no_gold(rid, r))
            if r.get("date_format_equivalence") is True and ctype != "default":
                errors.append(f"{rid}: 仅 regression/Q011、Q041 与 default 可标日期等价")

    for ctype, expected in EXPECTED_CASE_COUNTS.items():
        actual = case_counts.get(ctype, 0)
        if actual != expected:
            errors.append(f"case_type={ctype} 数量应为 {expected}，实际 {actual}")

    if len(multi_turn_ids) < 6:
        errors.append(f"多轮题应至少 6 题，实际 {len(multi_turn_ids)}")
    for ctype in ("default", "clarify", "no_data"):
        if sum(1 for r in records if r["case_type"] == ctype and r.get("turns")) != 2:
            errors.append(f"{ctype} 多轮题应为 2 题（clarify→answer/default→answer/no_data→answer）")

    return errors, {
        "case": case_counts, "behavior": behavior_counts, "multi_turn": multi_turn_ids,
    }


def check_no_gold(rid: str, r: dict) -> list[str]:
    errors = []
    if r.get("gold_sql") is not None:
        errors.append(f"{rid}: 不得包含 gold_sql")
    if r.get("gold_tables"):
        errors.append(f"{rid}: gold_tables 必须为空")
    if r.get("result_snapshot"):
        errors.append(f"{rid}: result_snapshot 必须为空")
    return errors


def check_gold(rid: str, r: dict, behavior: str) -> list[str]:
    out = []
    if not isinstance(r.get("gold_sql"), str) or not r["gold_sql"].strip():
        out.append(f"{rid}: {behavior} 缺少 gold_sql")
        return out
    if not isinstance(r.get("gold_tables"), list) or not r["gold_tables"]:
        out.append(f"{rid}: {behavior} 的 gold_tables 必须非空")
    if not isinstance(r.get("result_snapshot"), list) or not r["result_snapshot"]:
        out.append(f"{rid}: {behavior} 的 result_snapshot 必须非空")
    out.extend(f"{rid}: {msg}" for msg in check_sql_text(r["gold_sql"]))
    return out


def check_multi_turn(r: dict) -> list[str]:
    errors: list[str] = []
    rid = r["id"]
    turns = r.get("turns")
    if not isinstance(turns, list) or len(turns) < 2:
        return [f"{rid}: turns 必须为 ≥2 的数组"]
    if r.get("case_type") not in ("default", "clarify", "no_data"):
        errors.append(f"{rid}: 多轮题 case_type 必须为 default/clarify/no_data")
    if r["question"] != turns[0].get("user"):
        errors.append(f"{rid}: 顶层 question 必须为 Turn1 的 user 文本")

    for idx, t in enumerate(turns, start=1):
        if not isinstance(t, dict):
            errors.append(f"{rid}: 第 {idx} 轮不是对象")
            continue
        if not isinstance(t.get("user"), str) or not t["user"].strip():
            errors.append(f"{rid}: 第 {idx} 轮 user 为空")
        tb = t.get("expected_behavior")
        if tb not in ("answer", "default", "clarify", "no_data", "non_sql"):
            errors.append(f"{rid}: 第 {idx} 轮 expected_behavior 非法 {tb!r}")
            continue
        if tb in ("answer", "default"):
            if not isinstance(t.get("gold_sql"), str) or not t["gold_sql"].strip():
                errors.append(f"{rid}: 第 {idx} 轮 {tb} 缺少 gold_sql")
            elif not isinstance(t.get("gold_tables"), list) or not t["gold_tables"]:
                errors.append(f"{rid}: 第 {idx} 轮 gold_tables 必须非空")
            elif not isinstance(t.get("result_snapshot"), list) or not t["result_snapshot"]:
                errors.append(f"{rid}: 第 {idx} 轮 result_snapshot 必须非空")
            if isinstance(t.get("gold_sql"), str):
                errors.extend(f"{rid} 第 {idx} 轮: {msg}" for msg in check_sql_text(t["gold_sql"]))
            if tb == "default" and not (t.get("default_assumption") or "").strip():
                errors.append(f"{rid}: 第 {idx} 轮 default 缺少 default_assumption")
        elif tb == "clarify":
            if t.get("gold_sql") is not None:
                errors.append(f"{rid}: 第 {idx} 轮 clarify 不得有 gold_sql")
            if not (t.get("clarification_hint") or "").strip():
                errors.append(f"{rid}: 第 {idx} 轮 clarify 缺少 clarification_hint")
        elif tb == "no_data":
            if t.get("gold_sql") is not None:
                errors.append(f"{rid}: 第 {idx} 轮 no_data 不得有 gold_sql")
            if not (t.get("no_data_reason") or "").strip():
                errors.append(f"{rid}: 第 {idx} 轮 no_data 缺少 no_data_reason")
        elif tb == "non_sql":
            if t.get("gold_sql") is not None:
                errors.append(f"{rid}: 第 {idx} 轮 non_sql 不得有 gold_sql")

    if turns[0].get("expected_behavior") != r["case_type"]:
        errors.append(f"{rid}: Turn1 行为必须等于 case_type")
    final = turns[-1]
    if final.get("expected_behavior") != "answer":
        errors.append(f"{rid}: 最终轮必须为 answer")
    if r.get("expected_behavior") != final.get("expected_behavior"):
        errors.append(f"{rid}: 顶层 expected_behavior 未镜像最终轮")
    for key in ("gold_sql", "gold_tables", "result_snapshot"):
        if r.get(key) != final.get(key):
            errors.append(f"{rid}: 顶层 {key} 未镜像最终轮")

    ctype = r["case_type"]
    if ctype == "clarify" and not (r.get("clarification_hint") or "").strip():
        errors.append(f"{rid}: 多轮 clarify 顶层缺少 clarification_hint（记录 Turn1 待澄清项）")
    if ctype == "no_data":
        if not (r.get("no_data_reason") or "").strip():
            errors.append(f"{rid}: 多轮 no_data 顶层缺少 no_data_reason")
        probe = r.get("value_probe")
        if not isinstance(probe, dict) or not probe.get("column_hint") or not probe.get("value"):
            errors.append(f"{rid}: 多轮 no_data 顶层缺少 value_probe")
    if ctype == "default" and not (r.get("default_assumption") or "").strip():
        errors.append(f"{rid}: 多轮 default 顶层缺少 default_assumption")
    return errors


async def run_db_checks(records: list[dict]) -> list[str]:
    errors: list[str] = []
    db = app_config.db_dw
    url = (
        f"mysql+asyncmy://{db.user}:{db.password}@{db.host}:{db.port}/{db.database}"
        "?charset=utf8mb4"
    )
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            dims = {}
            for key, sql in DIM_QUERIES.items():
                result = await conn.execute(text(sql))
                dims[key] = {str(m["v"]) for m in result.mappings().fetchall()}

            for r in records:
                rid = r["id"]
                if r["case_type"] == "no_data":
                    probe = r.get("value_probe") or {}
                    col, val = probe.get("column_hint"), str(probe.get("value"))
                    if col not in dims:
                        errors.append(f"{rid}: value_probe.column_hint 非法 {col!r}")
                    elif val in dims[col]:
                        errors.append(f"{rid}: no_data 声明的缺失值 {val!r} 实际存在于 {col}")
                    if val not in (r.get("no_data_reason") or ""):
                        errors.append(f"{rid}: no_data_reason 未写明缺失值 {val!r}")

                targets = []
                if r.get("turns"):
                    targets = [(f"{rid} 第 {i} 轮", t) for i, t in enumerate(r["turns"], 1)]
                else:
                    targets = [(rid, r)]
                for label, t in targets:
                    sql = t.get("gold_sql")
                    if not isinstance(sql, str) or not sql.strip():
                        continue
                    try:
                        result = await conn.execute(text(sql))
                        rows = [dict(m) for m in result.mappings().fetchall()]
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"{label}: gold_sql 执行失败 {type(e).__name__}: {e}")
                        continue
                    if not rows:
                        errors.append(f"{label}: gold_sql 返回空结果集")
                        continue
                    errors.extend(compare_snapshot(label, t.get("result_snapshot") or [], rows))
    finally:
        await engine.dispose()
    return errors


def print_summary(records: list[dict], stats: dict, dataset_path: Path) -> None:
    print(f"数据集: {dataset_path}")
    print(f"总题数: {len(records)}")
    print("case_type:")
    for ctype in CASE_TYPES:
        print(f"  {ctype:<12} {stats['case'].get(ctype, 0)}  (期望 {EXPECTED_CASE_COUNTS[ctype]})")
    print("expected_behavior:")
    for behavior in ("answer", "default", "clarify", "no_data", "non_sql"):
        print(f"  {behavior:<12} {stats['behavior'].get(behavior, 0)}")
    print(f"多轮题({len(stats['multi_turn'])}): {' '.join(stats['multi_turn'])}")
    print(f"dataset sha256: {sha256_file(dataset_path)}")


def main() -> int:
    print("=" * 60)
    records, load_errors = load_dataset(DEFAULT_DATASET)
    source_records, source_errors = load_dataset(C_DATASET)
    errors = list(load_errors) + [f"C 源数据集: {e}" for e in source_errors]
    source = {r["id"]: r for r in source_records}
    forbidden = forbidden_ids()

    structure, stats = check_structure(records, source, forbidden)
    errors.extend(structure)
    if records:
        errors.extend(asyncio.run(run_db_checks(records)))

    print_summary(records, stats, DEFAULT_DATASET)
    print("=" * 60)

    if errors:
        print(f"[FAIL] 共 {len(errors)} 个问题:")
        for e in errors:
            print(f"  - {e}")
        return 1

    print(
        "[PASS] C5 数据集校验通过：90 条（回归 30 + 新题 60）、四类各 15、"
        "行为字段齐全、gold 可执行且快照一致、无 C4/B5 holdout 题号"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
