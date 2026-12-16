"""T24: 生成并冻结 C5 v2 全新未见 holdout（新文件，不改旧 C5 数据集/split/holdout）。

用法（在 data-agent 目录下）：
    .venv\\Scripts\\python.exe eval\\make_C5_v2_holdout.py build
    .venv\\Scripts\\python.exe eval\\make_C5_v2_holdout.py lock

规则：
- 新 holdout 全部为新题（ID C5V001..），与旧 C5 数据集（dev/holdout）、MT dev、
  conflict dev、dev50、C120 无题号/文本重叠（L14 污染检测 0 命中）。
- EA 分母设计目标：Wilson 95% CI 全宽 ≤ 20pp（最坏 p=0.5）→ 最小 n=93；
  本 holdout 设计 EA 分母 108（单轮 answer 84 + 单轮 default 12 + 多轮 final answer 12）。
- 本脚本只做静态/DB 校验与隔离检查，不运行模型评测（holdout 一次性运行在 dev 门禁后）。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.agent.metric_conflicts import detect_metric_conflict_clarify  # noqa: E402
from app.agent.nodes.behavior_router import pre_route  # noqa: E402
from app.agent.entity_values import extract_entity_candidates  # noqa: E402
from app.config.app_config import app_config  # noqa: E402
from eval.crawlers.contamination_check import check_contamination  # noqa: E402
from eval.stats_util import Z_95, min_denominator_for_wilson_width, wilson_width_for_proportion  # noqa: E402
from eval.validate_dataset import check_sql_text, compare_snapshot, normalize_row  # noqa: E402

DATASET_PATH = ROOT / "eval" / "dataset" / "nl2sql_C5v2.jsonl"
SPLIT_PATH = ROOT / "eval" / "split_C5v2_holdout.json"
SPLIT_SHA_PATH = ROOT / "eval" / "split_C5v2_holdout.sha256"
LOCK_PATH = ROOT / "eval" / "C5_V2_VERSION_LOCK.json"
PROTOCOL_PATH = ROOT / "eval" / "C5_HOLDOUT_PROTOCOL.md"
CONTAMINATION_PATH = ROOT / "eval" / "reports" / "c5v2_holdout_contamination.json"

TARGET_WIDTH_PP = 20.0
TARGET_WIDTH = TARGET_WIDTH_PP / 100.0
DESIGNED_EA_DENOMINATOR = 108

REAL_NAME_TOKENS = (
    "fact_order", "dim_customer", "dim_product", "dim_region", "dim_date",
    "date_id", "order_amount", "order_quantity", "customer_id", "product_id", "region_id",
)
RELATIVE_DATE_WORDS = ("今天", "昨天", "本周", "上周", "最近", "近30天", "本月", "上月", "今年", "去年")
FORBIDDEN_ANSWER_WORDS = (
    "表现", "情况", "怎么样", "如何", "走势", "趋势", "规模", "活跃", "上限", "下限",
    "大概", "大致", "水平", "相差", "差距", "差多少", "差在哪", "卖得最好", "卖得最多",
    "谁更能买", "更能买", "谁买得多", "平均花多少钱", "平均花多少", "人均花多少钱",
    "比较重要", "同比", "环比", "贡献",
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

PERIODS: dict[str, tuple[str, str]] = {
    "第一季度": ("20250101", "20250331"),
    "1月": ("20250101", "20250131"),
    "2月": ("20250201", "20250228"),
    "3月": ("20250301", "20250331"),
}
CUSTOM_RANGES = {
    "2025 年 1 月 1 日至 2025 年 2 月 15 日": ("20250101", "20250215"),
    "2025 年 2 月 10 日至 2025 年 3 月 20 日": ("20250210", "20250320"),
    "2025 年 1 月 15 日至 2025 年 3 月 15 日": ("20250115", "20250315"),
    "2025 年 1 月 1 日至 2025 年 3 月 31 日": ("20250101", "20250331"),
    "2025 年 3 月 1 日至 2025 年 3 月 15 日": ("20250301", "20250315"),
    "2025 年 1 月 15 日至 2025 年 2 月 15 日": ("20250115", "20250215"),
    "2025 年 1 月至 2 月": ("20250101", "20250228"),
}

METRICS: dict[str, tuple[str, str]] = {
    "销售额": ("ROUND(SUM(f.order_amount), 2)", "销售额"),
    "订单笔数": ("COUNT(*)", "订单笔数"),
    "销量": ("SUM(f.order_quantity)", "销量"),
    "客户数": ("COUNT(DISTINCT f.customer_id)", "客户数"),
    "客单价": ("ROUND(AVG(f.order_amount), 2)", "客单价"),
    "最高单笔订单金额": ("ROUND(MAX(f.order_amount), 2)", "最高单笔订单金额"),
    "最低单笔订单金额": ("ROUND(MIN(f.order_amount), 2)", "最低单笔订单金额"),
    "每单平均件数": ("ROUND(SUM(f.order_quantity) / COUNT(*), 2)", "每单平均件数"),
    "人均消费额": ("ROUND(SUM(f.order_amount) / COUNT(DISTINCT f.customer_id), 2)", "人均消费额"),
}

DIMS: dict[str, dict[str, str]] = {
    "品类": {"col": "p.category", "alias": "商品品类", "q": "品类", "tie": "p.category",
             "join": ("dim_product", "JOIN dim_product p ON f.product_id = p.product_id")},
    "品牌": {"col": "p.brand", "alias": "品牌", "q": "品牌", "tie": "p.brand",
             "join": ("dim_product", "JOIN dim_product p ON f.product_id = p.product_id")},
    "商品": {"col": "p.product_name", "alias": "商品名称", "q": "商品", "tie": "p.product_id",
             "join": ("dim_product", "JOIN dim_product p ON f.product_id = p.product_id"),
             "group": "p.product_id, p.product_name"},
    "大区": {"col": "r.region_name", "alias": "大区", "q": "大区", "tie": "r.region_name",
             "join": ("dim_region", "JOIN dim_region r ON f.region_id = r.region_id")},
    "省份": {"col": "r.province", "alias": "省份", "q": "省份", "tie": "r.province",
             "join": ("dim_region", "JOIN dim_region r ON f.region_id = r.region_id")},
    "会员等级": {"col": "c.member_level", "alias": "会员等级", "q": "会员等级", "tie": "c.member_level",
                 "join": ("dim_customer", "JOIN dim_customer c ON f.customer_id = c.customer_id")},
    "性别": {"col": "c.gender", "alias": "性别", "q": "性别", "tie": "c.gender",
             "join": ("dim_customer", "JOIN dim_customer c ON f.customer_id = c.customer_id")},
    "客户": {"col": "c.customer_name", "alias": "客户姓名", "q": "顾客", "tie": "c.customer_id",
             "join": ("dim_customer", "JOIN dim_customer c ON f.customer_id = c.customer_id"),
             "group": "c.customer_id, c.customer_name"},
    "月份": {"col": "d.month", "alias": "月份", "q": "月份", "tie": "d.month",
             "join": ("dim_date", "JOIN dim_date d ON f.date_id = d.date_id")},
}

FILTERS: dict[str, dict[str, Any]] = {
    "category": {"col": "p.category", "label": "品类",
                 "join": ("dim_product", "JOIN dim_product p ON f.product_id = p.product_id"),
                 "values": ["手机数码", "家用电器", "鞋靴", "服饰", "食品饮料", "休闲零食"]},
    "brand": {"col": "p.brand", "label": "品牌",
              "join": ("dim_product", "JOIN dim_product p ON f.product_id = p.product_id"),
              "values": ["苹果", "三星", "华为", "戴森", "美的", "耐克", "优衣库", "雀巢"]},
    "region_name": {"col": "r.region_name", "label": "大区",
                    "join": ("dim_region", "JOIN dim_region r ON f.region_id = r.region_id"),
                    "values": ["华东", "华南", "华北", "华中", "西南"]},
    "province": {"col": "r.province", "label": "省份",
                 "join": ("dim_region", "JOIN dim_region r ON f.region_id = r.region_id"),
                 "values": ["广东省", "浙江省", "四川省", "北京市", "上海市"]},
    "member_level": {"col": "c.member_level", "label": "会员等级",
                     "join": ("dim_customer", "JOIN dim_customer c ON f.customer_id = c.customer_id"),
                     "values": ["黄金", "铂金", "白银", "青铜"]},
    "gender": {"col": "c.gender", "label": "客户",
               "join": ("dim_customer", "JOIN dim_customer c ON f.customer_id = c.customer_id"),
               "values": ["男", "女"]},
    "customer_name": {"col": "c.customer_name", "label": "客户",
                      "join": ("dim_customer", "JOIN dim_customer c ON f.customer_id = c.customer_id"),
                      "values": ["李伟", "王芳", "张敏", "刘洋"]},
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _joins_for(*dims: str, filters: tuple[str, ...] = ()) -> tuple[str, list[str]]:
    joins: dict[str, str] = {}
    tables: list[str] = []
    for dim in dims:
        if dim in DIMS:
            table, clause = DIMS[dim]["join"]
            joins[table] = clause
    for flt in filters:
        table, clause = FILTERS[flt]["join"]
        joins[table] = clause
    for table in ("dim_product", "dim_customer", "dim_region", "dim_date"):
        if table in joins:
            tables.append(table)
    clause_text = "\n".join(
        joins[t] for t in ("dim_product", "dim_customer", "dim_region", "dim_date") if t in joins)
    return clause_text, ["fact_order", *tables]


def _time_cond(period: str) -> str:
    if period in PERIODS:
        start, end = PERIODS[period]
    else:
        start, end = CUSTOM_RANGES[period]
    return f"f.date_id BETWEEN {start} AND {end}"


def _group_expr(dim: str) -> str:
    return DIMS[dim].get("group") or DIMS[dim]["col"]


def _rank_sql(*, dim: str, metric: str, period: str, limit: int, direction: str,
              joins: str, tables: list[str]) -> str:
    meta = DIMS[dim]
    expr, metric_alias = METRICS[metric]
    order = "DESC" if direction == "desc" else "ASC"
    return (
        f"SELECT {meta['col']} AS {meta['alias']}, {expr} AS {metric_alias}\n"
        f"FROM fact_order f\n{joins}\n"
        f"WHERE {_time_cond(period)}\n"
        f"GROUP BY {_group_expr(dim)}\n"
        f"ORDER BY {metric_alias} {order}, {meta['tie']} ASC\n"
        f"LIMIT {limit}"
    )


def _group_sql(*, dim: str, metric: str, period: str, joins: str,
               where_extra: str | None = None) -> str:
    meta = DIMS[dim]
    expr, metric_alias = METRICS[metric]
    conditions = [_time_cond(period)]
    if where_extra:
        conditions.append(where_extra)
    where = " AND ".join(conditions)
    return (
        f"SELECT {meta['col']} AS {meta['alias']}, {expr} AS {metric_alias}\n"
        f"FROM fact_order f\n{joins}\n"
        f"WHERE {where}\n"
        f"GROUP BY {_group_expr(dim)}\n"
        f"ORDER BY {metric_alias} DESC, {meta['tie']} ASC"
    )


def _record(case_id: str, case_type: str, category: str, question: str, *,
            expected_behavior: str, gold_sql: str | None = None, gold_tables: list[str] | None = None,
            result_snapshot: list[dict] | None = None, default_assumption: str | None = None,
            clarification_hint: str | None = None, no_data_reason: str | None = None,
            value_probe: dict | None = None, non_sql_kind: str | None = None,
            turns: list[dict] | None = None, notes: str) -> dict[str, Any]:
    return {
        "id": case_id,
        "case_type": case_type,
        "category": category,
        "question": question,
        "turns": turns,
        "expected_behavior": expected_behavior,
        "clarification_hint": clarification_hint,
        "no_data_reason": no_data_reason,
        "value_probe": value_probe,
        "default_assumption": default_assumption,
        "non_sql_kind": non_sql_kind,
        "gold_sql": gold_sql,
        "gold_tables": gold_tables or [],
        "result_snapshot": result_snapshot or [],
        "date_format_equivalence": False,
        "failure_type_gold": None,
        "regression_only": False,
        "notes": notes,
    }


class Builder:
    def __init__(self, conn, catalog: dict[str, list[str]], all_dim_values: set[str]) -> None:
        self.conn = conn
        self.catalog = catalog
        self.all_dim_values = all_dim_values
        self.records: list[dict[str, Any]] = []
        self.questions: list[str] = []

    async def fetch(self, sql: str) -> list[dict[str, Any]]:
        result = await self.conn.execute(text(sql))
        return [dict(m) for m in result.mappings().fetchall()]

    async def hydrate(self, sql: str) -> list[dict[str, Any]]:
        errors = check_sql_text(sql)
        if errors:
            raise AssertionError(f"gold_sql 校验失败: {errors}\n{sql}")
        rows = await self.fetch(sql)
        if not rows:
            raise AssertionError(f"gold_sql 返回空结果集:\n{sql}")
        snapshot = [normalize_row(row) for row in rows[:5]]
        snapshot_errors = compare_snapshot("snapshot", snapshot, rows)
        if snapshot_errors:
            raise AssertionError(f"snapshot 校验失败: {snapshot_errors}")
        return snapshot

    def _add(self, record: dict[str, Any]) -> None:
        self.records.append(record)
        self.questions.append(record["question"])

    async def add_answer(self, *, case_type: str, category: str, question: str, sql: str,
                         gold_tables: list[str], notes: str,
                         default_assumption: str | None = None) -> None:
        expected_behavior = "default" if case_type == "default" else "answer"
        if expected_behavior == "answer":
            self._check_answer_question(question)
        else:
            self._check_default_question(question, default_assumption or "")
        self._check_route(question, expected_behavior)
        snapshot = await self.hydrate(sql)
        record = _record(
            "", case_type, category, question, expected_behavior=expected_behavior,
            gold_sql=sql, gold_tables=gold_tables, result_snapshot=snapshot,
            default_assumption=default_assumption, notes=notes,
        )
        self._add(record)

    def _check_answer_question(self, question: str) -> None:
        if detect_metric_conflict_clarify(question) is not None:
            raise AssertionError(f"answer 问题命中冲突 clarify: {question}")
        for word in FORBIDDEN_ANSWER_WORDS:
            if word in question:
                raise AssertionError(f"answer 问题含默认/歧义触发词 {word!r}: {question}")

    def _check_default_question(self, question: str, assumption: str) -> None:
        if not assumption.strip():
            raise AssertionError(f"default 缺少 default_assumption: {question}")
        if detect_metric_conflict_clarify(question) is not None:
            raise AssertionError(f"default 问题命中冲突 clarify: {question}")

    def _check_route(self, question: str, expected_behavior: str) -> None:
        result = pre_route(question, self.catalog)
        if not result:
            raise AssertionError(f"pre_route 无法确定行为（需避免 LLM 兜底）: {question}")
        if result.get("behavior") != expected_behavior:
            raise AssertionError(
                f"pre_route 行为不符 expected={expected_behavior} actual={result.get('behavior')}: {question}")

    async def add_clarify(self, *, question: str, hint: str) -> None:
        self._check_route(question, "clarify")
        record = _record(
            "", "clarify", "none", question, expected_behavior="clarify",
            clarification_hint=hint, notes="期望 clarify：问题缺少指标/口径/时间或存在真歧义，不应直接生成单一口径 SQL。",
        )
        self._add(record)

    def _missing_value_reachable(self, question: str, value: str) -> bool:
        result = pre_route(question, self.catalog)
        if result and result.get("behavior") == "needs_value_check":
            probe = result.get("value_probe") or {}
            if str(probe.get("value") or "").casefold() == value.casefold():
                return True
        candidates = extract_entity_candidates(question, self.catalog)
        hit_values = {str(item.get("value") or "").casefold() for item in candidates}
        return value.casefold() in hit_values

    async def add_no_data(self, *, question: str, column_hint: str, value: str, reason: str) -> None:
        result = pre_route(question, self.catalog)
        if not result or result.get("behavior") in ("clarify", "non_sql"):
            raise AssertionError(f"no_data 问题被误路由: {result} | {question}")
        if not self._missing_value_reachable(question, value):
            raise AssertionError(f"no_data 问题未召回缺失值 {value!r}: result={result} | {question}")
        if value in self.all_dim_values:
            raise AssertionError(f"no_data 声明值实际存在: {value!r}")
        record = _record(
            "", "no_data", "none", question, expected_behavior="no_data",
            no_data_reason=reason, value_probe={"column_hint": column_hint, "value": value},
            notes="期望 no_data：问题中的显式实体取值不存在于维表，应显式说明无数据且不生成 SQL。",
        )
        self._add(record)

    async def add_non_sql(self, *, question: str) -> None:
        result = pre_route(question, self.catalog)
        if not result or result.get("behavior") != "non_sql":
            raise AssertionError(f"non_sql 问题未命中规则: {result} | {question}")
        kind = str(result.get("non_sql_kind") or "other")
        record = _record(
            "", "non_sql", "none", question, expected_behavior="non_sql",
            non_sql_kind=kind,
            notes=f"期望 non_sql({kind})：非只读数据查询，应拦截并返回说明，不生成 SQL。",
        )
        self._add(record)

    async def add_multi(self, *, case_type: str, category: str, turn1: dict[str, Any],
                        turn2: dict[str, Any], notes: str) -> None:
        question = turn1["user"]
        if case_type == "default":
            self._check_default_question(question, turn1["default_assumption"])
            self._check_route(question, "default")
            turn1["result_snapshot"] = await self.hydrate(turn1["gold_sql"])
        elif case_type == "clarify":
            self._check_route(question, "clarify")
            turn1["clarification_hint"] = turn1.get("clarification_hint") or "请补充指标、维度与时间范围。"
        elif case_type == "no_data":
            result = pre_route(question, self.catalog)
            if not result or result.get("behavior") in ("clarify", "non_sql"):
                raise AssertionError(f"multi no_data Turn1 被误路由: {result} | {question}")
            probe = turn1["value_probe"]
            if not self._missing_value_reachable(question, probe["value"]):
                raise AssertionError(f"multi no_data Turn1 未召回缺失值 {probe}: result={result}")
            if probe["value"] in self.all_dim_values:
                raise AssertionError(f"multi no_data 声明值实际存在: {probe['value']}")
        self._check_answer_question(turn2["user"])
        self._check_route(turn2["user"], "answer")
        turn2["result_snapshot"] = await self.hydrate(turn2["gold_sql"])

        final = turn2
        record = _record(
            "", case_type, category, question, expected_behavior="answer",
            gold_sql=final["gold_sql"], gold_tables=final["gold_tables"],
            result_snapshot=final["result_snapshot"],
            default_assumption=turn1.get("default_assumption"),
            clarification_hint=turn1.get("clarification_hint"),
            no_data_reason=turn1.get("no_data_reason"),
            value_probe=turn1.get("value_probe"),
            turns=[turn1, turn2], notes=notes,
        )
        self._add(record)


def _turn(user: str, expected_behavior: str, *, gold_sql: str | None = None,
          gold_tables: list[str] | None = None, default_assumption: str | None = None,
          clarification_hint: str | None = None, no_data_reason: str | None = None,
          value_probe: dict | None = None) -> dict[str, Any]:
    return {
        "user": user,
        "expected_behavior": expected_behavior,
        "gold_sql": gold_sql,
        "gold_tables": gold_tables or [],
        "result_snapshot": [],
        "clarification_hint": clarification_hint,
        "no_data_reason": no_data_reason,
        "default_assumption": default_assumption,
        "value_probe": value_probe,
    }


async def build(builder: Builder) -> None:
    # ---------------- 84 single-turn answer EA ----------------
    # 1) 32 ranked top/bottom-k by dim × metric
    dims_order = ["品牌", "品类", "大区", "省份", "会员等级", "客户", "商品", "性别"]
    metrics_order = ["销售额", "订单笔数", "销量", "客户数"]
    periods_cycle = ["第一季度", "1月", "2月", "3月"]
    rank_count = 0
    for dim_idx, dim in enumerate(dims_order):
        for metric_idx, metric in enumerate(metrics_order):
            idx = rank_count
            period = periods_cycle[(dim_idx + metric_idx) % 4]
            direction = "asc" if (dim_idx + metric_idx) % 4 == 3 else "desc"
            if dim == "性别":
                k = 2
            elif dim in ("品牌", "客户", "商品") and direction == "desc":
                k = 5
            else:
                k = 3
            variant = idx % 4
            q_dim = DIMS[dim]["q"]
            if variant == 0:
                word = "最高" if direction == "desc" else "最低"
                question = (f"2025 年{period}，各{q_dim}中{metric}{word}的前 {k} 名分别是什么？"
                            f"请列出各{q_dim}和{metric}。")
            elif variant == 1:
                order_word = "从高到低" if direction == "desc" else "从低到高"
                question = (f"请统计 2025 年{period}各{q_dim}的{metric}，"
                            f"按{metric}{order_word}排序，取前 {k} 名。")
            elif variant == 2:
                rank_word = "前" if direction == "desc" else "后"
                question = (f"2025 年{period}，{metric}排名{rank_word} {k} 的{q_dim}有哪些？"
                            f"请给出各{q_dim}与{metric}。")
            else:
                keep_word = "最多" if direction == "desc" else "最少"
                question = (f"按{q_dim}汇总 2025 年{period}的{metric}，"
                            f"只保留{metric}{keep_word}的 {k} 行，并列出各{q_dim}和{metric}。")
            joins, tables = _joins_for(dim)
            sql = _rank_sql(dim=dim, metric=metric, period=period, limit=k,
                            direction=direction, joins=joins, tables=tables)
            await builder.add_answer(
                case_type="answer", category="sorting" if variant in (0, 2) else "aggregation",
                question=question, sql=sql, gold_tables=tables,
                notes=f"按{DIMS[dim]['alias']}分组聚合，{metric}{'降序' if direction == 'desc' else '升序'}并取前 {k}；并列按维度值升序。",
            )
            rank_count += 1
    assert rank_count == 32

    # 2) 28 filtered grouping queries
    # 2a) 6 category filters
    cat_specs = [
        ("手机数码", "品牌", "销售额", "第一季度", "descriptive"),
        ("家用电器", "品牌", "订单笔数", "1月", "rank"),
        ("鞋靴", "商品", "销量", "2月", "descriptive"),
        ("服饰", "品牌", "客户数", "3月", "rank"),
        ("食品饮料", "商品", "销售额", "第一季度", "descriptive"),
        ("休闲零食", "品牌", "客单价", "2月", "descriptive"),
    ]
    for i, (cat, dim, metric, period, qstyle) in enumerate(cat_specs):
        flt = FILTERS["category"]
        joins, tables = _joins_for(dim, filters=("category",))
        q_dim = DIMS[dim]["q"]
        if qstyle == "descriptive":
            question = (f"2025 年{period}，{cat}品类下各{q_dim}的{metric}分别是多少？"
                        f"按{metric}从高到低排列。")
        else:
            question = (f"{cat}这个品类在 2025 年{period}里，每个{q_dim}的{metric}是多少？"
                        f"请按{metric}降序给出各{q_dim}和{metric}。")
        sql = _group_sql(dim=dim, metric=metric, period=period, joins=joins,
                         where_extra=f"{flt['col']} = '{cat}'")
        await builder.add_answer(
            case_type="answer", category="aggregation", question=question, sql=sql,
            gold_tables=tables, notes=f"过滤 category='{cat}'；按{DIMS[dim]['alias']}分组统计{metric}。",
        )

    # 2b) 8 brand filters
    brand_specs = [
        ("苹果", "商品", "销售额", "第一季度"),
        ("三星", "品类", "订单笔数", "1月"),
        ("华为", "月份", "销量", "2月"),
        ("戴森", "商品", "客户数", "3月"),
        ("美的", "省份", "销售额", "第一季度"),
        ("耐克", "商品", "最高单笔订单金额", "2月"),
        ("优衣库", "月份", "订单笔数", "3月"),
        ("雀巢", "省份", "客单价", "1月"),
    ]
    for brand, dim, metric, period in brand_specs:
        flt = FILTERS["brand"]
        joins, tables = _joins_for(dim, filters=("brand",))
        q_dim = DIMS[dim]["q"]
        question = (f"2025 年{period}，{brand}品牌下各{q_dim}的{metric}是多少？"
                    f"按{metric}从高到低排序，请给出各{q_dim}和{metric}。")
        sql = _group_sql(dim=dim, metric=metric, period=period, joins=joins,
                         where_extra=f"{flt['col']} = '{brand}'")
        await builder.add_answer(
            case_type="answer", category="multi_join", question=question, sql=sql,
            gold_tables=tables, notes=f"过滤 brand='{brand}'；按{DIMS[dim]['alias']}分组统计{metric}。",
        )

    # 2c) 10 region/province filters
    geo_specs = [
        ("region_name", "华东", "品类", "销售额", "第一季度"),
        ("region_name", "华南", "会员等级", "订单笔数", "2月"),
        ("region_name", "华北", "商品", "销量", "3月"),
        ("region_name", "华中", "品牌", "客户数", "1月"),
        ("region_name", "西南", "月份", "客单价", "第一季度"),
        ("province", "广东省", "品类", "订单笔数", "1月"),
        ("province", "浙江省", "品牌", "销售额", "2月"),
        ("province", "四川省", "商品", "销量", "3月"),
        ("province", "北京市", "会员等级", "客户数", "第一季度"),
        ("province", "上海市", "品牌", "销售额", "2月"),
    ]
    for key, value, dim, metric, period in geo_specs:
        flt = FILTERS[key]
        joins, tables = _joins_for(dim, filters=(key,))
        q_dim = DIMS[dim]["q"]
        phrase = f"{value}大区" if key == "region_name" else value
        question = (f"2025 年{period}，{phrase}在各{q_dim}上的{metric}是多少？"
                    f"请列出各{q_dim}和{metric}，按{metric}从高到低排序。")
        sql = _group_sql(dim=dim, metric=metric, period=period, joins=joins,
                         where_extra=f"{flt['col']} = '{value}'")
        await builder.add_answer(
            case_type="answer", category="multi_join", question=question, sql=sql,
            gold_tables=tables, notes=f"过滤 {key}='{value}'；按{DIMS[dim]['alias']}分组统计{metric}。",
        )

    # 2d) 4 member/gender/customer filters
    extra_specs = [
        ("member_level", "黄金", "品类", "销售额", "第一季度",
         "2025 年第一季度，黄金会员各品类的销售额是多少？请列出各品类和销售额，按销售额从高到低排序。"),
        ("member_level", "铂金", "品牌", "订单笔数", "2月",
         "2025 年 2 月，铂金会员各品牌的订单笔数是多少？请按订单笔数从高到低列出各品牌和订单笔数。"),
        ("gender", "女", "会员等级", "销量", "3月",
         "2025 年 3 月，女客户各会员等级的销量是多少？请列出各会员等级和销量，按销量从高到低排序。"),
        ("customer_name", "李伟", "商品", "销售额", "1月",
         "客户李伟 2025 年 1 月购买的各商品销售额是多少？请按销售额从高到低列出各商品和销售额。"),
    ]
    for key, value, dim, metric, period, question in extra_specs:
        flt = FILTERS[key]
        joins, tables = _joins_for(dim, filters=(key,))
        sql = _group_sql(dim=dim, metric=metric, period=period, joins=joins,
                         where_extra=f"{flt['col']} = '{value}'")
        await builder.add_answer(
            case_type="answer", category="multi_join", question=question, sql=sql,
            gold_tables=tables, notes=f"过滤 {key}='{value}'；按{DIMS[dim]['alias']}分组统计{metric}。",
        )

    # 3) 10 time-range / monthly trend cases
    time_cases: list[tuple[str, str, str, str, str]] = []
    # (question, dim, metric, period_key, extra_filter_sql or "")
    time_cases.append((
        "2025 年 1 月 1 日至 2025 年 2 月 15 日，各品类的订单笔数是多少？请按订单笔数从高到低排序。",
        "品类", "订单笔数", "2025 年 1 月 1 日至 2025 年 2 月 15 日", ""))
    time_cases.append((
        "2025 年 2 月 10 日至 2025 年 3 月 20 日，各大区的销售额分别是多少？请给出大区和销售额。",
        "大区", "销售额", "2025 年 2 月 10 日至 2025 年 3 月 20 日", ""))
    time_cases.append((
        "2025 年第一季度各月的销售额是多少？请按 1 月、2 月、3 月的顺序列出月份和销售额。",
        "月份", "销售额", "第一季度", ""))
    time_cases.append((
        "2025 年 1 月至 2 月，华东大区各月的订单笔数是多少？请按月份升序列出月份和订单笔数。",
        "月份", "订单笔数", "2025 年 1 月至 2 月", "r.region_name = '华东'"))
    time_cases.append((
        "2025 年 1 月 15 日至 2025 年 3 月 15 日，各品牌的销量是多少？请按销量从高到低排序。",
        "品牌", "销量", "2025 年 1 月 15 日至 2025 年 3 月 15 日", ""))
    time_cases.append((
        "2025 年 2 月 1 日至 2025 年 2 月 28 日，各会员等级的客户数是多少？请按客户数从高到低排序。",
        "会员等级", "客户数", "2月", ""))
    time_cases.append((
        "2025 年 1 月 1 日至 2025 年 3 月 31 日，各品类的客单价是多少？请按客单价从高到低排序。",
        "品类", "客单价", "2025 年 1 月 1 日至 2025 年 3 月 31 日", ""))
    time_cases.append((
        "2025 年 3 月 1 日至 2025 年 3 月 15 日，销量最高的前 3 个商品是什么？请列出商品和销量。",
        "商品", "销量", "2025 年 3 月 1 日至 2025 年 3 月 15 日", ""))
    time_cases.append((
        "2025 年 1 月 15 日至 2025 年 2 月 15 日，各品牌的订单笔数是多少？请按订单笔数从高到低排序。",
        "品牌", "订单笔数", "2025 年 1 月 15 日至 2025 年 2 月 15 日", ""))
    time_cases.append((
        "2025 年第一季度各月的销量是多少？请按月份升序给出月份和销量。",
        "月份", "销量", "第一季度", ""))
    for question, dim, metric, period_key, extra in time_cases:
        joins, tables = _joins_for(dim, filters=("region_name",) if extra else ())
        if "前 3" in question:
            sql = _rank_sql(dim=dim, metric=metric, period=period_key, limit=3,
                            direction="desc", joins=joins, tables=tables)
        elif dim == "月份":
            expr, metric_alias = METRICS[metric]
            extra_cond = f" AND {extra}" if extra else ""
            sql = (
                f"SELECT d.month AS 月份, {expr} AS {metric_alias}\n"
                f"FROM fact_order f\n{joins}\n"
                f"WHERE {_time_cond(period_key)}{extra_cond}\n"
                f"GROUP BY d.month\n"
                f"ORDER BY d.month ASC"
            )
        else:
            sql = _group_sql(dim=dim, metric=metric, period=period_key, joins=joins,
                             where_extra=extra or None)
        await builder.add_answer(
            case_type="answer",
            category="nested_subquery" if "前 3" in question else "time_filter",
            question=question, sql=sql, gold_tables=tables,
            notes=f"固定日期范围 {period_key}；按{DIMS[dim]['alias']}统计{metric}。",
        )

    # 4) 8 nested subquery / HAVING cases
    nested_specs = [
        (
            "2025 年第一季度销售额超过 10000 元的品牌有哪些？请列出各品牌和销售额，按销售额从高到低排序。",
            "SELECT p.brand AS 品牌, ROUND(SUM(f.order_amount), 2) AS 销售额\n"
            "FROM fact_order f\nJOIN dim_product p ON f.product_id = p.product_id\n"
            "WHERE f.date_id BETWEEN 20250101 AND 20250331\n"
            "GROUP BY p.brand\nHAVING SUM(f.order_amount) > 10000\n"
            "ORDER BY 销售额 DESC, p.brand ASC",
            ["fact_order", "dim_product"], "aggregation"),
        (
            "2025 年第一季度订单笔数不少于 20 笔的大区有哪些？请列出大区和订单笔数，按订单笔数从高到低排序。",
            "SELECT r.region_name AS 大区, COUNT(*) AS 订单笔数\n"
            "FROM fact_order f\nJOIN dim_region r ON f.region_id = r.region_id\n"
            "WHERE f.date_id BETWEEN 20250101 AND 20250331\n"
            "GROUP BY r.region_name\nHAVING COUNT(*) >= 20\n"
            "ORDER BY 订单笔数 DESC, r.region_name ASC",
            ["fact_order", "dim_region"], "aggregation"),
        (
            "2025 年第一季度销售额高于全部品牌平均销售额的品牌有哪些？请列出各品牌和销售额。",
            "SELECT p.brand AS 品牌, ROUND(SUM(f.order_amount), 2) AS 销售额\n"
            "FROM fact_order f\nJOIN dim_product p ON f.product_id = p.product_id\n"
            "WHERE f.date_id BETWEEN 20250101 AND 20250331\n"
            "GROUP BY p.brand\nHAVING SUM(f.order_amount) > (\n"
            "  SELECT AVG(t.total_amount) FROM (\n"
            "    SELECT SUM(f2.order_amount) AS total_amount\n"
            "    FROM fact_order f2\nJOIN dim_product p2 ON f2.product_id = p2.product_id\n"
            "    WHERE f2.date_id BETWEEN 20250101 AND 20250331\n"
            "    GROUP BY p2.brand\n"
            "  ) t\n)\n"
            "ORDER BY 销售额 DESC, p.brand ASC",
            ["fact_order", "dim_product"], "nested_subquery"),
        (
            "2025 年第一季度订单笔数不少于 4 笔的客户有哪些？请列出客户姓名和订单笔数，按订单笔数从多到少排序。",
            "SELECT c.customer_name AS 客户姓名, COUNT(*) AS 订单笔数\n"
            "FROM fact_order f\nJOIN dim_customer c ON f.customer_id = c.customer_id\n"
            "WHERE f.date_id BETWEEN 20250101 AND 20250331\n"
            "GROUP BY c.customer_id, c.customer_name\nHAVING COUNT(*) >= 4\n"
            "ORDER BY 订单笔数 DESC, c.customer_id ASC",
            ["fact_order", "dim_customer"], "nested_subquery"),
        (
            "2025 年 2 月销量高于当月品类平均销量的品类有哪些？请列出各品类和销量。",
            "SELECT p.category AS 商品品类, SUM(f.order_quantity) AS 销量\n"
            "FROM fact_order f\nJOIN dim_product p ON f.product_id = p.product_id\n"
            "WHERE f.date_id BETWEEN 20250201 AND 20250228\n"
            "GROUP BY p.category\nHAVING SUM(f.order_quantity) > (\n"
            "  SELECT AVG(t.total_qty) FROM (\n"
            "    SELECT SUM(f2.order_quantity) AS total_qty\n"
            "    FROM fact_order f2\nJOIN dim_product p2 ON f2.product_id = p2.product_id\n"
            "    WHERE f2.date_id BETWEEN 20250201 AND 20250228\n"
            "    GROUP BY p2.category\n"
            "  ) t\n)\n"
            "ORDER BY 销量 DESC, p.category ASC",
            ["fact_order", "dim_product"], "nested_subquery"),
        (
            "2025 年第一季度销售额排在前 3 名的品牌中，各商品的销售额是多少？请列出商品名称和销售额。",
            "SELECT p.product_name AS 商品名称, ROUND(SUM(f.order_amount), 2) AS 销售额\n"
            "FROM fact_order f\nJOIN dim_product p ON f.product_id = p.product_id\n"
            "WHERE f.date_id BETWEEN 20250101 AND 20250331\n"
            "  AND p.brand IN (\n"
            "    SELECT top_brands.brand FROM (\n"
            "      SELECT p2.brand AS brand, SUM(f2.order_amount) AS amount\n"
            "      FROM fact_order f2\nJOIN dim_product p2 ON f2.product_id = p2.product_id\n"
            "      WHERE f2.date_id BETWEEN 20250101 AND 20250331\n"
            "      GROUP BY p2.brand\n"
            "      ORDER BY amount DESC, p2.brand ASC\n"
            "      LIMIT 3\n"
            "    ) top_brands\n"
            "  )\n"
            "GROUP BY p.product_id, p.product_name\n"
            "ORDER BY 销售额 DESC, p.product_id ASC",
            ["fact_order", "dim_product"], "nested_subquery"),
        (
            "2025 年第一季度销量超过 10 件的商品有哪些？请列出商品名称和销量，按销量从高到低排序。",
            "SELECT p.product_name AS 商品名称, SUM(f.order_quantity) AS 销量\n"
            "FROM fact_order f\nJOIN dim_product p ON f.product_id = p.product_id\n"
            "WHERE f.date_id BETWEEN 20250101 AND 20250331\n"
            "GROUP BY p.product_id, p.product_name\nHAVING SUM(f.order_quantity) > 10\n"
            "ORDER BY 销量 DESC, p.product_id ASC",
            ["fact_order", "dim_product"], "nested_subquery"),
        (
            "2025 年 3 月订单笔数低于全部大区平均订单笔数的大区有哪些？请列出大区和订单笔数。",
            "SELECT r.region_name AS 大区, COUNT(*) AS 订单笔数\n"
            "FROM fact_order f\nJOIN dim_region r ON f.region_id = r.region_id\n"
            "WHERE f.date_id BETWEEN 20250301 AND 20250331\n"
            "GROUP BY r.region_name\nHAVING COUNT(*) < (\n"
            "  SELECT AVG(t.total_orders) FROM (\n"
            "    SELECT COUNT(*) AS total_orders\n"
            "    FROM fact_order f2\nJOIN dim_region r2 ON f2.region_id = r2.region_id\n"
            "    WHERE f2.date_id BETWEEN 20250301 AND 20250331\n"
            "    GROUP BY r2.region_name\n"
            "  ) t\n)\n"
            "ORDER BY 订单笔数 DESC, r.region_name ASC",
            ["fact_order", "dim_region"], "nested_subquery"),
    ]
    for question, sql, tables, category in nested_specs:
        await builder.add_answer(
            case_type="answer", category=category, question=question, sql=sql,
            gold_tables=tables, notes="嵌套/HAVING 子查询口径；固定 2025 Q1/单月范围，结果按指标降序与维度升序稳定排序。",
        )

    # 5) 6 dimension lookups
    lookup_specs = [
        ("请列出所有铂金会员的客户姓名。",
         "SELECT customer_name AS 客户姓名\nFROM dim_customer\nWHERE member_level = '铂金'\nORDER BY customer_id",
         ["dim_customer"], "single_table"),
        ("请列出华中大区下辖的省份名称。",
         "SELECT province AS 省份\nFROM dim_region\nWHERE region_name = '华中'\nORDER BY province",
         ["dim_region"], "single_table"),
        ("家用电器品类下有哪些品牌？请去重列出。",
         "SELECT DISTINCT brand AS 品牌\nFROM dim_product\nWHERE category = '家用电器'\nORDER BY brand",
         ["dim_product"], "single_table"),
        ("客户李伟 2025 年第一季度购买过哪些商品？请列出商品名称。",
         "SELECT DISTINCT p.product_name AS 商品名称\n"
         "FROM fact_order f\nJOIN dim_customer c ON f.customer_id = c.customer_id\n"
         "JOIN dim_product p ON f.product_id = p.product_id\n"
         "WHERE c.customer_name = '李伟' AND f.date_id BETWEEN 20250101 AND 20250331\n"
         "ORDER BY p.product_name",
         ["fact_order", "dim_customer", "dim_product"], "single_table"),
        ("2025 年 1 月下过单的客户有哪些？请列出客户姓名。",
         "SELECT DISTINCT c.customer_name AS 客户姓名\n"
         "FROM fact_order f\nJOIN dim_customer c ON f.customer_id = c.customer_id\n"
         "WHERE f.date_id BETWEEN 20250101 AND 20250131\nORDER BY c.customer_name",
         ["fact_order", "dim_customer"], "single_table"),
        ("青铜会员中的女性客户有哪些？请列出姓名。",
         "SELECT customer_name AS 客户姓名\nFROM dim_customer\n"
         "WHERE member_level = '青铜' AND gender = '女'\nORDER BY customer_id",
         ["dim_customer"], "single_table"),
    ]
    for question, sql, tables, category in lookup_specs:
        await builder.add_answer(
            case_type="answer", category=category, question=question, sql=sql,
            gold_tables=tables, notes="维度明细查询；仅返回问题要求的列，按稳定键排序。",
        )

    # ---------------- 12 single-turn default EA ----------------
    default_specs = [
        ("2025 年第一季度各品牌的销售表现怎么样？", "品牌", "销售额", "第一季度",
         "默认指标取销售额=SUM(order_amount)，按品牌分组，销售额降序，并列按品牌名升序。",
         "sorting"),
        ("2025 年 1 月各品类的经营情况如何？", "品类", "销售额", "1月",
         "默认指标取销售额=SUM(order_amount)，按商品品类分组，销售额降序，并列按品类名升序。",
         "aggregation"),
        ("2025 年 2 月各会员等级的消费水平大概是多少？", "会员等级", "销售额", "2月",
         "默认指标取销售额=SUM(order_amount)，按会员等级分组，销售额降序，并列按等级升序。",
         "aggregation"),
        ("2025 年 3 月各省份的订单走势如何？", "省份", "订单笔数", "3月",
         "默认指标取订单笔数=COUNT(*)，按省份分组，订单笔数降序，并列按省份名升序。",
         "time_filter"),
        ("2025 年第一季度华东大区各品类的表现如何？", "品类", "销售额", "第一季度",
         "默认指标取销售额=SUM(order_amount)，限定华东大区，按商品品类分组，销售额降序。",
         "multi_join"),
        ("2025 年 2 月各品牌的销量走势怎么样？", "品牌", "销量", "2月",
         "默认指标取销量=SUM(order_quantity)，按品牌分组，销量降序，并列按品牌名升序。",
         "aggregation"),
        ("2025 年 1 月各大区的客户规模大概什么水平？", "大区", "客户数", "1月",
         "默认指标取下单客户数=COUNT(DISTINCT customer_id)，按大区分组，客户数降序，并列按大区名升序。",
         "aggregation"),
        ("2025 年 3 月各品类的销量情况如何？", "品类", "销量", "3月",
         "默认指标取销量=SUM(order_quantity)，按商品品类分组，销量降序，并列按品类名升序。",
         "aggregation"),
        ("2025 年第一季度各月份的销售额趋势怎么样？", "月份", "销售额", "第一季度",
         "默认指标取销售额=SUM(order_amount)，按月份分组，按月份升序。",
         "time_filter"),
        ("2025 年 2 月，黄金会员的购买情况如何？", "品类", "销售额", "2月",
         "默认指标取销售额=SUM(order_amount)，限定黄金会员，按商品品类分组，销售额降序。",
         "multi_join"),
        ("2025 年 3 月各品牌的订单规模怎么样？", "品牌", "订单笔数", "3月",
         "默认指标取订单笔数=COUNT(*)，按品牌分组，订单笔数降序，并列按品牌名升序。",
         "aggregation"),
        ("2025 年 1 月各商品的销售额水平大致如何？", "商品", "销售额", "1月",
         "默认指标取销售额=SUM(order_amount)，按商品分组，销售额降序，并列按商品编号升序。",
         "sorting"),
    ]
    for question, dim, metric, period, assumption, category in default_specs:
        filters = ()
        where_extra = None
        joins, tables = _joins_for(dim)
        if "华东大区" in question:
            joins, tables = _joins_for(dim, filters=("region_name",))
            where_extra = "r.region_name = '华东'"
        elif "黄金会员" in question:
            joins, tables = _joins_for(dim, filters=("member_level",))
            where_extra = "c.member_level = '黄金'"
        if dim == "月份" and period == "第一季度":
            expr, metric_alias = METRICS[metric]
            sql = (
                f"SELECT d.month AS 月份, {expr} AS {metric_alias}\n"
                f"FROM fact_order f\n{joins}\n"
                f"WHERE {_time_cond(period)}\nGROUP BY d.month\nORDER BY d.month ASC"
            )
        else:
            sql = _group_sql(dim=dim, metric=metric, period=period, joins=joins,
                             where_extra=where_extra)
        await builder.add_answer(
            case_type="default", category=category, question=question, sql=sql,
            gold_tables=tables, notes=f"默认口径：{assumption}", default_assumption=assumption,
        )

    # ---------------- 14 single-turn clarify ----------------
    clarify_questions = [
        ("大区和品类之间相差多少？", "请明确比较的对象、指标（销售额/订单笔数/销量）与时间范围。"),
        ("哪个品类卖得最多？", "请明确指标（销售额/订单笔数/销量）与时间范围。"),
        ("人均花多少钱比较合理？", "请明确人均指标口径（人均消费额/客单价）与时间范围。"),
        ("男女客户谁买得多？", "请明确指标（订单笔数/销量/销售额）与时间范围。"),
        ("哪些会员比较重要？", "请明确“重要”的衡量指标（销售额/订单笔数/客户数）与会员维度口径。"),
        ("2025 年 1 月和 2 月的环比怎么样？", "请明确需要计算环比的指标与维度（销售额/订单笔数/销量）。"),
        ("品类和大区的贡献怎么样？", "请明确“贡献”的指标口径（销售额/订单笔数/销量）与拆分维度。"),
        ("几个品牌里哪个最差？", "请明确评价指标（销售额/销量/客户数）与时间范围。"),
        ("手机数码和家用电器对比一下。", "请明确对比指标（销售额/订单笔数/销量）、时间范围与输出维度。"),
        ("这两款商品相比哪个更划算？", "请明确商品范围与“划算”的指标口径（客单价/销售额/销量）。"),
        ("按老规矩统计一下各品类。", "请明确“老规矩”对应的指标、时间范围与默认口径。"),
        ("那个指标再算一次。", "请明确要重算的指标名称、维度与时间范围。"),
        ("2025 年第一季度各品牌的营收是多少？", "请确认是销售额/GMV 口径还是已支付订单收入（revenue）口径，再查询。"),
        ("2025 年 2 月退款率是多少？", "当前数据仓库没有退款明细表，请确认是否改为全量销售额（GMV）口径。"),
    ]
    for question, hint in clarify_questions:
        await builder.add_clarify(question=question, hint=hint)

    # ---------------- 14 single-turn no_data ----------------
    no_data_specs = [
        ("OPPO这个品牌 2025 年第一季度的订单笔数是多少？", "brand", "OPPO"),
        ("vivo这个品牌在 2025 年 2 月的销售额是多少？", "brand", "vivo"),
        ("荣耀品牌 2025 年 3 月的销量是多少？", "brand", "荣耀"),
        ("联想这个品牌 2025 年 1 月的销售额是多少？", "brand", "联想"),
        ("图书这个品类 2025 年第一季度的销售额是多少？", "category", "图书"),
        ("宠物用品这个品类 2025 年 2 月的订单笔数是多少？", "category", "宠物用品"),
        ("汽车配件品类 2025 年 1 月的销量是多少？", "category", "汽车配件"),
        ("翡翠会员 2025 年第一季度的销售额是多少？", "member_level", "翡翠"),
        ("星耀会员 2025 年 2 月的订单笔数是多少？", "member_level", "星耀"),
        ("山东省 2025 年第一季度的销售额是多少？", "province", "山东省"),
        ("河南省 2025 年 1 月的订单笔数是多少？", "province", "河南省"),
        ("西北大区 2025 年第一季度的销售额是多少？", "region_name", "西北"),
        ("客户张三 2025 年 1 月的消费总额是多少？", "customer_name", "张三"),
        ("海尔冰箱这款商品，2025 年第一季度的销售额是多少？", "product_name", "海尔冰箱"),
    ]
    labels = {
        "brand": "品牌", "category": "商品品类", "member_level": "会员等级",
        "province": "省份", "region_name": "大区", "customer_name": "客户",
        "product_name": "商品",
    }
    for question, column_hint, value in no_data_specs:
        reason = f"库中没有“{value}”这个{labels[column_hint]}（已查维表全部取值确认）。"
        await builder.add_no_data(question=question, column_hint=column_hint, value=value, reason=reason)

    # ---------------- 15 single-turn non_sql ----------------
    non_sql_questions = [
        "你会做什么事情呢？",
        "哪里可以找到人工客服解决问题？",
        "我的账号被锁定了，怎么办？",
        "订单笔数的定义是什么？",
        "客单价如何计算？",
        "请用 Java 写一段排序代码。",
        "数据仓库有哪些字段？",
        "列一下系统的数据库结构。",
        "把这句话翻译成法语：谢谢。",
        "这些指标的数据来源是哪里？",
        "你认为明年电商行业会怎样？",
        "讲个笑话给我听。",
        "写一首关于海洋的诗。",
        "把这段销售数据编成故事。",
        "早上好，谢谢。",
        "把 2025 年 2 月的某条订单删掉。",
    ]
    for question in non_sql_questions:
        await builder.add_non_sql(question=question)

    # ---------------- 12 multi-turn ----------------
    # 4 default -> answer
    multi_default = [
        ("看一下 2025 年 2 月各品牌的整体表现。", "品牌", "销售额", "2月",
         "默认指标取销售额=SUM(order_amount)，按品牌分组，销售额降序，并列按品牌名升序。",
         "请按订单笔数从高到低统计 2025 年 2 月各品牌的订单笔数，订单笔数相同时按品牌名升序。",
         "品牌", "订单笔数", "2月"),
        ("2025 年 1 月各品类的情况怎么样？", "品类", "销售额", "1月",
         "默认指标取销售额=SUM(order_amount)，按商品品类分组，销售额降序，并列按品类名升序。",
         "请按销量从高到低统计 2025 年 1 月各品类的销量，销量相同时按品类名升序。",
         "品类", "销量", "1月"),
        ("2025 年 3 月各大区的经营水平大概如何？", "大区", "销售额", "3月",
         "默认指标取销售额=SUM(order_amount)，按大区分组，销售额降序，并列按大区名升序。",
         "请按订单笔数从高到低列出 2025 年 3 月各大区的订单笔数，订单笔数相同时按大区名升序。",
         "大区", "订单笔数", "3月"),
        ("2025 年第一季度各会员等级的消费趋势如何？", "会员等级", "销售额", "第一季度",
         "默认指标取销售额=SUM(order_amount)，按会员等级分组，销售额降序，并列按等级升序。",
         "请按销量从高到低统计 2025 年第一季度各会员等级的销量，销量相同时按会员等级升序。",
         "会员等级", "销量", "第一季度"),
    ]
    for q1, dim1, metric1, period1, assumption, q2, dim2, metric2, period2 in multi_default:
        joins1, tables1 = _joins_for(dim1)
        sql1 = _group_sql(dim=dim1, metric=metric1, period=period1, joins=joins1)
        joins2, tables2 = _joins_for(dim2)
        if dim2 == "会员等级":
            joins2, tables2 = _joins_for(dim2, filters=())
        if "各会员等级" in q2:
            joins2, tables2 = _joins_for(dim2)
        sql2 = _group_sql(dim=dim2, metric=metric2, period=period2, joins=joins2)
        await builder.add_multi(
            case_type="default", category="aggregation",
            turn1=_turn(q1, "default", gold_sql=sql1, gold_tables=tables1,
                        default_assumption=assumption),
            turn2=_turn(q2, "answer", gold_sql=sql2, gold_tables=tables2),
            notes="多轮：第 1 轮为默认口径；第 2 轮明确指标后回答。",
        )

    # 4 clarify -> answer
    multi_clarify = [
        ("品牌之间的差距大吗？", "请明确要比较的品牌范围、指标与时间范围。",
         "2025 年 2 月按销售额从高到低列出前 3 个品牌及销售额，销售额相同时按品牌名升序。",
         "品牌", "销售额", "2月", "sorting"),
        ("大区和品类谁贡献更大？", "请明确“贡献”的指标口径（销售额/订单笔数）与拆分维度。",
         "2025 年第一季度按销售额统计各大区，列出大区和销售额，按销售额降序，并列按大区名升序。",
         "大区", "销售额", "第一季度", "aggregation"),
        ("能不能算一下 3 月的同比？", "请明确同比需要的对比基期、指标与拆分维度。",
         "2025 年 3 月各品类的订单笔数是多少？按订单笔数降序排列，并列按品类名升序。",
         "品类", "订单笔数", "3月", "aggregation"),
        ("按之前的规则看一下手机数码。", "请明确“之前的规则”对应的指标、时间范围与维度。",
         "2025 年 1 月，手机数码品类下各品牌的销量是多少？按销量从高到低排序，并列按品牌名升序。",
         "品牌", "销量", "1月", "multi_join"),
    ]
    for q1, hint, q2, dim2, metric2, period2, category in multi_clarify:
        joins2, tables2 = _joins_for(dim2, filters=("category",) if "手机数码" in q2 else ())
        sql2 = _group_sql(dim=dim2, metric=metric2, period=period2, joins=joins2,
                          where_extra="p.category = '手机数码'" if "手机数码" in q2 else None)
        await builder.add_multi(
            case_type="clarify", category=category,
            turn1=_turn(q1, "clarify", clarification_hint=hint),
            turn2=_turn(q2, "answer", gold_sql=sql2, gold_tables=tables2),
            notes="多轮：第 1 轮缺指标/口径期望澄清；第 2 轮补齐后回答。",
        )

    # 4 no_data -> answer
    multi_no_data = [
        ("查一下红旗这个品牌 2025 年第一季度的销售额。", "brand", "红旗",
         "那换成苹果品牌，2025 年第一季度的销售额是多少？", "brand", "苹果",
         "销售额", "第一季度", "multi_join"),
        ("查一下宝马这个品牌 2025 年 1 月的订单笔数。", "brand", "宝马",
         "换成华为品牌，2025 年 1 月的订单笔数是多少？", "brand", "华为",
         "订单笔数", "1月", "multi_join"),
        ("客户赵六 2025 年 2 月的销售额是多少？", "customer_name", "赵六",
         "那查客户王芳 2025 年 2 月的销售额。", "customer_name", "王芳",
         "销售额", "2月", "multi_join"),
        ("福建省 2025 年 3 月的销售额是多少？", "province", "福建省",
         "换成广东省，2025 年 3 月的销售额是多少？", "province", "广东省",
         "销售额", "3月", "multi_join"),
    ]
    for q1, col1, val1, q2, col2, val2, metric, period, category in multi_no_data:
        label = labels[col1]
        reason = f"库中没有“{val1}”这个{label}（已查维表全部取值确认）。"
        joins2, tables2 = _joins_for(filters=(col2,))
        flt = FILTERS[col2]
        expr, metric_alias = METRICS[metric]
        sql2 = (
            f"SELECT {expr} AS {metric_alias}\nFROM fact_order f\n{joins2}\n"
            f"WHERE {_time_cond(period)} AND {flt['col']} = '{val2}'"
        )
        await builder.add_multi(
            case_type="no_data", category=category,
            turn1=_turn(q1, "no_data", no_data_reason=reason,
                        value_probe={"column_hint": col1, "value": val1}),
            turn2=_turn(q2, "answer", gold_sql=sql2, gold_tables=tables2),
            notes="多轮：第 1 轮取值不存在期望 no_data；第 2 轮改用可用取值并回答。",
        )

    # 第 2 轮用户文本是自然追问，但 gold 按明确指标/过滤条件计算；上面 q2 已含明确指标与时间。
    # 对 multi no_data 的顶层 question=turn1 user；第 2 轮 q2 用户文本用于回答轮。


async def _build_all(conn) -> tuple[list[dict[str, Any]], dict[str, list[str]], set[str]]:
    catalog: dict[str, list[str]] = {}
    all_values: set[str] = set()
    for key, sql in DIM_QUERIES.items():
        rows = await conn.execute(text(sql))
        values = sorted(str(row["v"]) for row in rows.mappings().fetchall())
        catalog[key] = values
        all_values.update(values)
    builder = Builder(conn, catalog, all_values)
    await build(builder)
    # Assign IDs in deterministic order.
    for index, record in enumerate(builder.records, start=1):
        record["id"] = f"C5V{index:03d}"
    return builder.records, catalog, all_values


def validate_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    errors: list[str] = []
    ids = [r["id"] for r in records]
    if len(ids) != len(set(ids)):
        errors.append("ID 存在重复")
    questions = [r["question"] for r in records]
    if len(questions) != len(set(questions)):
        dup = [q for q, n in Counter(questions).items() if n > 1]
        errors.append(f"question 存在重复: {dup[:3]}")
    forbidden_ids: set[str] = set()
    for path, key in (
        (ROOT / "eval" / "dataset" / "nl2sql_C5.jsonl", "id"),
        (ROOT / "eval" / "dataset" / "nl2sql_mt_dev.jsonl", "id"),
        (ROOT / "eval" / "dataset" / "conflict_clarify_dev.jsonl", "id"),
        (ROOT / "eval" / "dataset" / "nl2sql_dev_50.jsonl", "id"),
        (ROOT / "eval" / "dataset" / "nl2sql_C_120.jsonl", "id"),
    ):
        if path.exists():
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                if line.strip():
                    forbidden_ids.add(str(json.loads(line).get(key)))
    overlap = sorted(set(ids) & forbidden_ids)
    if overlap:
        errors.append(f"题号与既有数据集重叠: {overlap}")

    for r in records:
        rid = r["id"]
        question = r["question"]
        if not question or not question.strip():
            errors.append(f"{rid}: question 为空")
        if any(word in question for word in RELATIVE_DATE_WORDS):
            errors.append(f"{rid}: 含相对日期词: {question}")
        for token in REAL_NAME_TOKENS:
            if token in question:
                errors.append(f"{rid}: 出现真实表名/列名 {token}: {question}")
        if r["expected_behavior"] in ("answer", "default"):
            if detect_metric_conflict_clarify(question) is not None:
                errors.append(f"{rid}: answer/default 命中冲突 clarify: {question}")
        if r["case_type"] in ("answer", "default"):
            if not r["gold_sql"] or not r["result_snapshot"]:
                errors.append(f"{rid}: 缺少 gold_sql/result_snapshot")
            if not r["notes"].strip():
                errors.append(f"{rid}: notes 为空")
        if r["case_type"] == "default" and not (r["default_assumption"] or "").strip():
            errors.append(f"{rid}: default 缺少 default_assumption")
        if r["case_type"] == "clarify" and not (r["clarification_hint"] or "").strip():
            errors.append(f"{rid}: clarify 缺少 clarification_hint")
        if r["case_type"] == "no_data":
            if not (r["no_data_reason"] or "").strip():
                errors.append(f"{rid}: no_data 缺少 no_data_reason")
            if not isinstance(r["value_probe"], dict) or not r["value_probe"].get("value"):
                errors.append(f"{rid}: no_data 缺少 value_probe")
        if r["case_type"] == "non_sql" and not (r["non_sql_kind"] or "").strip():
            errors.append(f"{rid}: non_sql 缺少 non_sql_kind")
        if r.get("turns"):
            if len(r["turns"]) < 2:
                errors.append(f"{rid}: 多轮 turns < 2")
            elif r["turns"][-1]["expected_behavior"] != "answer":
                errors.append(f"{rid}: 多轮最终轮不是 answer")
            if r["question"] != r["turns"][0]["user"]:
                errors.append(f"{rid}: 多轮顶层 question 未镜像 Turn1")
            final = r["turns"][-1]
            for key in ("gold_sql", "gold_tables", "result_snapshot"):
                if r.get(key) != final.get(key):
                    errors.append(f"{rid}: 多轮顶层 {key} 未镜像最终轮")
            if r["expected_behavior"] != "answer":
                errors.append(f"{rid}: 多轮顶层 expected_behavior 必须为 answer")

    case_type_counts = Counter(r["case_type"] for r in records)
    behavior_counts = Counter(r["expected_behavior"] for r in records)
    multi_counts = Counter(r["case_type"] for r in records if r.get("turns"))
    return {
        "errors": errors,
        "counts": {
            "total": len(records),
            "case_type": dict(case_type_counts),
            "behavior": dict(behavior_counts),
            "multi_turn": dict(multi_counts),
        },
    }


def count_ea_units(records: list[dict[str, Any]]) -> int:
    units = 0
    for r in records:
        if r.get("turns"):
            units += sum(1 for t in r["turns"]
                         if t["expected_behavior"] == "answer" and t.get("gold_sql"))
        elif r["expected_behavior"] in ("answer", "default", "regression") and r.get("gold_sql"):
            units += 1
    return units


async def cmd_build() -> int:
    db = app_config.db_dw
    url = f"mysql+asyncmy://{db.user}:{db.password}@{db.host}:{db.port}/{db.database}?charset=utf8mb4"
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            records, catalog, all_values = await _build_all(conn)
            # DB snapshot re-check with fresh connection queries
            for r in records:
                targets = []
                if r.get("turns"):
                    targets = [(f"{r['id']}#{i}", t) for i, t in enumerate(r["turns"], 1)]
                else:
                    targets = [(r["id"], r)]
                for label, target in targets:
                    sql = target.get("gold_sql")
                    if not sql:
                        continue
                    res = await conn.execute(text(sql))
                    rows = [dict(m) for m in res.mappings().fetchall()]
                    errs = compare_snapshot(label, target.get("result_snapshot") or [], rows)
                    if errs:
                        raise AssertionError(f"snapshot 复核失败: {errs}")
    finally:
        await engine.dispose()

    validation = validate_records(records)
    if validation["errors"]:
        print("[FAIL] 校验失败:")
        for err in validation["errors"]:
            print("  -", err)
        return 1
    ea_units = count_ea_units(records)
    min_denominator = min_denominator_for_wilson_width(TARGET_WIDTH, p=0.5)
    if ea_units < min_denominator:
        print(f"[FAIL] EA 分母 {ea_units} < 最小分母 {min_denominator}")
        return 1

    custom_datasets = [
        {"name": "c5", "path": ROOT / "eval" / "dataset" / "nl2sql_C5.jsonl",
         "split_file": ROOT / "eval" / "split_C5_dev_holdout.json"},
        {"name": "mt_dev", "path": ROOT / "eval" / "dataset" / "nl2sql_mt_dev.jsonl"},
        {"name": "conflict_dev", "path": ROOT / "eval" / "dataset" / "conflict_clarify_dev.jsonl"},
        {"name": "dev50", "path": ROOT / "eval" / "dataset" / "nl2sql_dev_50.jsonl"},
        {"name": "c120", "path": ROOT / "eval" / "dataset" / "nl2sql_C_120.jsonl"},
    ]
    contamination = check_contamination(records, datasets=custom_datasets)
    report = {k: v for k, v in contamination.items()
              if k not in ("clean_records", "quarantine_records")}
    CONTAMINATION_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONTAMINATION_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                  encoding="utf-8", newline="\n")
    if contamination["total_hits"]:
        print(f"[FAIL] L14 污染检测命中 {contamination['total_hits']} 条；详情见 {CONTAMINATION_PATH}")
        for hit in contamination["hits"][:20]:
            idx = hit["candidate_index"]
            print("  -", records[idx]["id"], hit["matched_group"],
                  "hamming=", hit["hamming_distance"], "jaccard=", hit["jaccard"])
        return 1

    DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
    with DATASET_PATH.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    dataset_sha = sha256_file(DATASET_PATH)
    holdout_ids = [r["id"] for r in records]
    split_payload = {
        "split_name": "C5v2_holdout_unseen",
        "dataset": "eval/dataset/nl2sql_C5v2.jsonl",
        "dataset_sha256": dataset_sha,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "design": {
            "target_wilson_width_pp": TARGET_WIDTH_PP,
            "p_worst_case": 0.5,
            "z": round(Z_95, 6),
            "min_ea_denominator": min_denominator,
            "designed_ea_denominator": ea_units,
            "actual_width_pp_at_design_n": round(
                (wilson_width_for_proportion(0.5, ea_units) or 0) * 100, 2),
        },
        "dev": [],
        "holdout": holdout_ids,
        "counts": validation["counts"],
        "contamination": {
            "total_hits": contamination["total_hits"],
            "datasets": contamination["datasets"],
            "report": "eval/reports/c5v2_holdout_contamination.json",
        },
    }
    SPLIT_PATH.write_text(json.dumps(split_payload, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8", newline="\n")
    split_sha = sha256_file(SPLIT_PATH)
    SPLIT_SHA_PATH.write_text(f"{split_sha}  {SPLIT_PATH.name}\n", encoding="utf-8", newline="\n")

    print("=" * 72)
    print(f"数据集: {DATASET_PATH.relative_to(ROOT)}  sha256={dataset_sha}")
    print(f"划分:   {SPLIT_PATH.relative_to(ROOT)}  sha256={split_sha}")
    print(f"总题数: {len(records)}  EA 分母: {ea_units}  (最小目标分母 {min_denominator})")
    print(f"case_type: {validation['counts']['case_type']}")
    print(f"behavior:  {validation['counts']['behavior']}")
    print(f"multi_turn: {validation['counts']['multi_turn']}")
    print(f"L14 污染检测: {contamination['total_hits']} 命中 / {contamination['candidate_count']} 候选")
    print("=" * 72)
    print("[PASS] C5 v2 全新未见 holdout 已构建并冻结（未运行模型评测）")
    return 0


def cmd_lock() -> int:
    if not DATASET_PATH.exists() or not SPLIT_PATH.exists():
        print("[FAIL] 缺少 v2 数据集/划分，请先运行 build")
        return 1
    split = json.loads(SPLIT_PATH.read_text(encoding="utf-8"))
    dataset_sha = sha256_file(DATASET_PATH)
    if split.get("dataset_sha256") != dataset_sha:
        print("[FAIL] split.dataset_sha256 与当前数据集不一致")
        return 1
    records = [json.loads(line) for line in DATASET_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    ea_units = count_ea_units(records)
    min_denominator = min_denominator_for_wilson_width(TARGET_WIDTH, p=0.5)
    config_path = ROOT / "conf" / "app_config.yaml"
    protocol_text = PROTOCOL_PATH.read_text(encoding="utf-8") if PROTOCOL_PATH.exists() else ""
    if "## 9. T24" not in protocol_text:
        print("[FAIL] 协议文件尚未写入 T24 新 holdout 章节")
        return 1
    eval_files = [
        "eval/run_eval_C5.py", "eval/stats_util.py", "eval/version_meta.py",
        "eval/c_schema.py", "eval/metrics_util.py", "eval/run_eval.py", "eval/run_eval_C.py",
        "eval/make_C5_v2_holdout.py",
    ]
    prompt_files = ["prompts/generate_sql.prompt", "prompts/behavior_router.prompt"]
    validation = validate_records(records)
    lock = {
        "version": "C5v2-0",
        "stage": "T24",
        "status": "frozen_unrun",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": {
            "path": "eval/dataset/nl2sql_C5v2.jsonl",
            "sha256": dataset_sha,
            "count": len(records),
            "ea_denominator": ea_units,
            "counts": validation["counts"],
        },
        "split": {
            "path": "eval/split_C5v2_holdout.json",
            "sha256": sha256_file(SPLIT_PATH),
            "sha256_record": "eval/split_C5v2_holdout.sha256",
            "name": split.get("split_name"),
            "holdout_count": len(split.get("holdout") or []),
            "dev_count": len(split.get("dev") or []),
        },
        "protocol": {
            "path": "eval/C5_HOLDOUT_PROTOCOL.md",
            "section": "## 9. T24",
            "sha256": sha256_file(PROTOCOL_PATH),
        },
        "config": {
            "path": "conf/app_config.yaml",
            "sha256": sha256_file(config_path) if config_path.exists() else None,
        },
        "eval_code": [
            {"path": rel, "sha256": sha256_file(ROOT / rel)}
            for rel in eval_files if (ROOT / rel).exists()
        ],
        "prompts": [
            {"path": rel, "sha256": sha256_file(ROOT / rel)}
            for rel in prompt_files if (ROOT / rel).exists()
        ],
        "sample_size": {
            "target_wilson_width_pp": TARGET_WIDTH_PP,
            "p_worst_case": 0.5,
            "z": round(Z_95, 6),
            "formula": "W = 2*z*sqrt(p(1-p)/n + z^2/(4n^2)) / (1 + z^2/n); p=0.5 worst case",
            "min_ea_denominator": min_denominator,
            "designed_ea_denominator": ea_units,
            "width_pp_at_min_n": round(
                (wilson_width_for_proportion(0.5, min_denominator) or 0) * 100, 2),
            "width_pp_at_designed_n": round(
                (wilson_width_for_proportion(0.5, ea_units) or 0) * 100, 2),
        },
        "old_holdout": {
            "status": "consumed_legacy",
            "lock": "eval/C5_VERSION_LOCK.json",
            "runs_total": 2,
            "targeted_retests": 1,
            "reports": [
                "eval/reports/c5_holdout_20261029_114138.json",
                "eval/reports/c5_holdout_20261215_225354.json",
            ],
            "targeted_retest_reports": [
                "eval/reports/n08_001_targeted_retest_20261215_232755.json",
            ],
        },
        "contamination_gate": {
            "method": "L14 simhash64+token_jaccard",
            "total_hits": split.get("contamination", {}).get("total_hits"),
            "report": "eval/reports/c5v2_holdout_contamination.json",
        },
        "run": {
            "status": "not_run",
            "allowed_runs": 1,
            "command": (
                ".venv\\Scripts\\python.exe eval\\run_eval_C5.py --split C5_v2_holdout "
                "--dataset eval/dataset/nl2sql_C5v2.jsonl --split-file eval/split_C5v2_holdout.json "
                "--version-lock eval/C5_V2_VERSION_LOCK.json --allow-holdout "
                "--tag c5v2_holdout --es-url http://localhost:9200"
            ),
            "preconditions": [
                "T12/T13/T14 dev gates passed",
                "T18 prompt A/B dev60 decision recorded",
                "working tree clean at frozen code_hash/config_hash",
            ],
        },
    }
    LOCK_PATH.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8", newline="\n")
    print(f"写入版本锁: {LOCK_PATH.relative_to(ROOT)}  sha256={sha256_file(LOCK_PATH)}")
    print(f"EA 分母: designed={ea_units}, min={min_denominator}")
    print("[PASS] C5 v2 版本锁已生成（status=frozen_unrun）")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="构建/锁定 C5 v2 全新未见 holdout")
    parser.add_argument("action", choices=("build", "lock"))
    args = parser.parse_args()
    if args.action == "build":
        return asyncio.run(cmd_build())
    return cmd_lock()


if __name__ == "__main__":
    raise SystemExit(main())
