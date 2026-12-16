"""D0-1 实体取值召回与 SQL 绑定校验（纯函数，无 LLM / DB 依赖）。

从“当前问题”里召回显式实体取值（品牌 / 大区 / 商品 / 品类 / 会员等级 / 省份等），
并检查生成 SQL 是否真正把这些取值绑定进查询条件。用于回答“取值不存在却执行全量聚合”
这一类失败。
"""

from __future__ import annotations

import re

from app.repositories.mysql.dw_mysql_repository import CATALOG_COLUMNS

# 通用词负向表：命中即不是“具体取值”
NEGATIVE_WORDS: frozenset[str] = frozenset({
    "等级", "这块", "那块", "方面", "情况", "表现", "趋势", "数据", "指标", "口径",
    "整体", "各种", "所有", "各", "维度", "排名", "明细", "对比", "分析", "统计",
    "看板", "报表", "结果", "最近", "今年", "去年", "本月", "这个月", "上个月",
    "平均", "总额", "占比", "客户", "品牌", "品类", "商品", "产品", "大区", "区域",
    "地区", "省份", "会员", "销售额", "订单", "销量", "金额", "利润", "价格", "数量",
    "人数", "时间", "范围",
})

# 通用行政区 / 大区词表（与库内取值无关）
REGION_GAZETTEER: frozenset[str] = frozenset({
    "东北", "西北", "东南", "中原", "港澳", "华南", "华东", "华北", "华中", "西南",
    "台港澳", "长三角", "珠三角", "京津冀", "江浙沪",
})

# 行业品类后缀词：把“海尔家电”切出“海尔”
INDUSTRY_NOUNS: tuple[str, ...] = (
    "家电", "手机", "空调", "电脑", "鞋", "运动鞋", "跑鞋", "夹克", "牛仔裤",
    "咖啡", "牛奶", "薯片", "饼干", "锅", "吸尘器", "电子书", "服饰", "零食", "数码",
)

# SQL / 技术停用词与“数字 + 单位”不得当取值
TECH_STOPWORDS: frozenset[str] = frozenset({
    "select", "from", "where", "group", "order", "sql", "python", "api", "top",
    "excel", "id", "ml", "kg", "cm", "mm",
})

_LENGTH_UNIT_RE = re.compile(r"(?i)^\d+(?:\.\d+)?\s*(?:ml|kg|g|cm|mm)?$")
_ASCII_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9._-]*(?:\s+[A-Za-z0-9][A-Za-z0-9._-]*)*")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fa5]{2,}")
_PROVINCE_SUFFIX_RE = re.compile(r"(省|市|自治区)$")
_PATTERN_PREFIX_STOPWORDS: tuple[str, ...] = (
    "再换成", "换成", "改为", "改成", "再看", "那", "这",
    "帮我看一下", "帮我看下", "帮我", "看一下", "看下", "查看", "查一下", "查询",
    "统计一下", "统计", "分析一下", "分析", "了解一下", "了解", "关于", "请问", "请",
    "购买过", "买过", "买了", "买", "卖过", "卖了", "包含", "包括", "列出",
)
_PATTERN_PREFIX_WINDOW = 10
_PATTERN_PREFIX_REJECT: frozenset[str] = frozenset({
    "这个", "那个", "这些", "那些", "什么", "哪个", "哪些", "每个", "每一", "一种",
    "这种", "那种", "此类", "这类", "那类", "相关", "上述", "下面", "上面", "该", "本",
})


def _normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _has_negative(value: str) -> bool:
    return any(word in value for word in NEGATIVE_WORDS)


def _is_numeric_like(value: str) -> bool:
    return bool(_LENGTH_UNIT_RE.match(value.strip()))


def _add_candidate(candidates: list[dict], spans: list[tuple[int, int]],
                   value: str, column_hint: str | None, source: str, confidence: str,
                   start: int = -1, end: int = -1) -> None:
    cleaned = _normalize_space(value)
    if len(cleaned) < 2 or _has_negative(cleaned) or _is_numeric_like(cleaned):
        return
    if any(item["value"].lower() == cleaned.lower() for item in candidates):
        return
    candidates.append({
        "value": cleaned,
        "column_hint": column_hint,
        "source": source,
        "confidence": confidence,
    })
    if start >= 0 and end > start:
        spans.append((start, end))


def _span_overlaps(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    return any(start < span_end and end > span_start for span_start, span_end in spans)


def _catalog_candidates(text: str, catalog: dict[str, list[str]],
                        candidates: list[dict], spans: list[tuple[int, int]]) -> None:
    lowered = text.lower()
    for column_hint in CATALOG_COLUMNS:
        for raw_value in catalog.get(column_hint) or []:
            value = _normalize_space(str(raw_value))
            if not value:
                continue
            match_text = value
            if column_hint == "province":
                stem = _PROVINCE_SUFFIX_RE.sub("", value)
                if value.lower() in lowered:
                    match_text = value
                elif len(stem) >= 2 and stem.lower() in lowered:
                    match_text = stem
                else:
                    continue
            elif value.lower() not in lowered:
                continue
            start = lowered.find(match_text.lower())
            _add_candidate(candidates, spans, value, column_hint, "catalog", "must_bind",
                           start, start + len(match_text))


def _gazetteer_candidates(text: str, candidates: list[dict],
                          spans: list[tuple[int, int]]) -> None:
    for word in sorted(REGION_GAZETTEER, key=len, reverse=True):
        index = text.find(word)
        if index < 0:
            continue
        _add_candidate(candidates, spans, word, "region_name", "gazetteer", "must_bind",
                       index, index + len(word))


def _trim_pattern_prefix(prefix: str) -> str:
    value = prefix
    changed = True
    while changed:
        changed = False
        for stop in _PATTERN_PREFIX_STOPWORDS:
            if value.startswith(stop):
                value = value[len(stop):]
                changed = True
                break
    return value


def _pattern_candidates(text: str, candidates: list[dict],
                        spans: list[tuple[int, int]]) -> None:
    # 1) ASCII 单词 / 多词 token
    for match in _ASCII_TOKEN_RE.finditer(text):
        value = _normalize_space(match.group(0))
        first = value.split()[0].lower()
        if len(value) < 3 or first in TECH_STOPWORDS or _is_numeric_like(value):
            continue
        if _span_overlaps(match.start(), match.end(), spans):
            continue
        _add_candidate(candidates, spans, value, None, "pattern", "candidate",
                       match.start(), match.end())

    # 2) 中文“实体 + 行业品类后缀”切分（海尔家电 → 海尔）
    for run_match in _CJK_RUN_RE.finditer(text):
        run = run_match.group(0)
        run_start = run_match.start()
        for noun in INDUSTRY_NOUNS:
            index = run.find(noun)
            while index >= 0:
                noun_start = run_start + index
                noun_end = noun_start + len(noun)
                # 行业词本身已在目录命中片段内（如“手机数码”）时不再切分，避免“买过/手机”误召回
                if _span_overlaps(noun_start, noun_end, spans):
                    index = run.find(noun, index + 1)
                    continue
                prefix = _trim_pattern_prefix(run[max(0, index - _PATTERN_PREFIX_WINDOW):index])[-4:]
                if len(prefix) >= 2 and prefix not in _PATTERN_PREFIX_REJECT:
                    start = run_start + max(0, index - len(prefix))
                    end = run_start + index
                    if not _span_overlaps(start, end, spans):
                        _add_candidate(candidates, spans, prefix, None, "pattern", "candidate",
                                       start, end)
                index = run.find(noun, index + 1)


def extract_entity_candidates(text: str, catalog: dict[str, list[str]] | None = None) -> list[dict]:
    """从问题文本召回显式实体取值。

    返回 ``[{"value", "column_hint", "source", "confidence"}]``：
    catalog 命中 / gazetteer 命中为 ``must_bind``；pattern 为 ``candidate``。
    任何命中 NEGATIVE_WORDS、长度 < 2、纯数字/单位的取值一律丢弃。
    """
    candidates: list[dict] = []
    spans: list[tuple[int, int]] = []
    cleaned = _normalize_space(text)
    if not cleaned:
        return candidates
    _catalog_candidates(cleaned, catalog or {}, candidates, spans)
    _gazetteer_candidates(cleaned, candidates, spans)
    _pattern_candidates(cleaned, candidates, spans)
    return candidates


def _normalize_value(value: str) -> str:
    return _normalize_space(value).lower()


# F-115：绑定检查只在过滤上下文里做，避免 SELECT 别名 / 注释 / ORDER BY 里的同名文本
# 被误当成“已绑定”。WHERE/HAVING 是主过滤位置；JOIN … ON 的谓词同样是过滤条件，
# 一并计入（否则合法的 ON 过滤会被判成未绑定）。
_FILTER_CLAUSE_END = frozenset({
    "group", "having", "order", "limit", "union", "intersect", "except",
    "window", "fetch", "for", "into", "offset", "qualify", "join", "inner",
    "left", "right", "full", "cross", "natural",
})
_ON_CLAUSE_END = frozenset({
    "join", "inner", "left", "right", "full", "cross", "natural", "where",
    "group", "having", "order", "limit", "union", "intersect", "except",
    "window", "offset", "fetch",
})
_SQL_SCAN_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[()]")


def _mask_sql_literals_and_comments(sql: str) -> str:
    """返回等长掩码：注释与单/双引号、反引号内容替换为空格，括号与关键字保留。"""
    out = list(sql)
    n = len(sql)
    i = 0
    state = "normal"
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if state == "normal":
            if ch == "-" and nxt == "-":
                out[i] = out[i + 1] = " "
                state = "line_comment"
                i += 2
                continue
            if ch == "/" and nxt == "*":
                out[i] = out[i + 1] = " "
                state = "block_comment"
                i += 2
                continue
            if ch == "#":
                out[i] = " "
                state = "line_comment"
                i += 1
                continue
            if ch in "'\"`":
                state = {"\'": "single", '\"': "double", "`": "backtick"}[ch]
            i += 1
            continue
        if state == "line_comment":
            if ch == "\n":
                state = "normal"
            else:
                out[i] = " "
            i += 1
            continue
        if state == "block_comment":
            if ch == "*" and nxt == "/":
                out[i] = out[i + 1] = " "
                state = "normal"
                i += 2
                continue
            if ch != "\n":
                out[i] = " "
            i += 1
            continue
        quote = {"single": "'", "double": '\"', "backtick": "`"}[state]
        if ch == "\\" and state != "backtick":
            out[i] = " "
            if i + 1 < n:
                out[i + 1] = " "
            i += 2
            continue
        if ch == quote:
            if nxt == quote:  # SQL 的 '' / "" 双写转义
                out[i] = out[i + 1] = " "
                i += 2
                continue
            state = "normal"
            i += 1
            continue
        if ch != "\n":
            out[i] = " "
        i += 1
    return "".join(out)


def _filter_context_text(sql: str) -> str:
    """抽取 WHERE / HAVING / JOIN … ON 子句文本（含子查询中的同类子句，F-115）。

    先掩码注释和字符串，再按括号深度找子句边界，避免把字面量/注释里的关键词当子句。
    """
    sql = sql or ""
    masked = _mask_sql_literals_and_comments(sql)
    tokens: list[tuple[str, int, int, int]] = []  # (word, start, end, depth)
    depth = 0
    for match in _SQL_SCAN_TOKEN_RE.finditer(masked):
        token = match.group(0)
        if token == "(":
            depth += 1
            continue
        if token == ")":
            depth = max(0, depth - 1)
            continue
        tokens.append((token.lower(), match.start(), match.end(), depth))

    regions: list[str] = []
    for index, (word, _start, end, clause_depth) in enumerate(tokens):
        if word not in ("where", "having", "on"):
            continue
        boundary = _ON_CLAUSE_END if word == "on" else _FILTER_CLAUSE_END
        region_end = len(sql)
        for next_word, next_start, _next_end, next_depth in tokens[index + 1:]:
            if next_depth < clause_depth:
                break
            if next_depth == clause_depth and next_word in boundary:
                region_end = next_start
                break
        regions.append(sql[end:region_end])
    return "\n".join(regions)


def check_value_binding(sql: str, values: list[str]) -> list[str]:
    """返回 SQL 中未绑定的取值列表；大小写不敏感，只在过滤上下文（WHERE/HAVING/ON）里匹配。

    含 ``%`` / ``_`` 的 LIKE 取值按去通配后的核心片段匹配；``values`` 为空返回 ``[]``。
    """
    if not values:
        return []
    lowered_sql = re.sub(r"\s+", " ", _filter_context_text(sql).lower())
    missing: list[str] = []
    for raw in values:
        value = _normalize_value(raw)
        if not value:
            continue
        fragments = [part for part in re.split(r"[%_]+", value) if part.strip()]
        if fragments:
            bound = all(fragment in lowered_sql for fragment in fragments)
        else:
            bound = False
        if not bound:
            missing.append(raw)
    return missing


def render_binding_violation(values: list[str]) -> str:
    """生成给修复 prompt 用的违规说明。"""
    items = "、".join(f"「{value}」" for value in values)
    return (f"问题中明确给出了取值 {items}，但当前 SQL 的查询条件里没有绑定该取值；"
            f"执行它会返回全量聚合结果。必须把该取值写入 WHERE/HAVING 条件。")
