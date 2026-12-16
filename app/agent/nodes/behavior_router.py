"""C5 行为路由：规则优先 + LLM 兜底，决定 answer/clarify/default/no_data/non_sql。

规则部分（``pre_route``）是纯函数，便于单测；只有规则判断不了时才调用 LLM。
"""

from __future__ import annotations

import json
import re
import time

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.entity_values import extract_entity_candidates
from app.agent.history import is_followup_carry, is_followup_question
from app.agent.llm import llm
from app.agent.metric_conflicts import detect_metric_conflict_clarify
from app.agent.observability import elapsed_ms, emit
from app.agent.sql_column_guard import current_question
from app.agent.state import DataAgentState
from app.core.logging import logger
from app.prompt.prompt_loader import load_prompt

BEHAVIORS = ("answer", "clarify", "default", "needs_value_check", "non_sql")

DEFAULT_ASSUMPTION = "销售额=SUM(order_amount)，时间=2025-01-01~2025-03-31"
DEFAULT_CLARIFY_QUESTION = "请明确要看的指标（销售总额/订单笔数/下单客户数）、维度与时间范围。"

# ---------------------------------------------------------------------------
# 规则用的词表 / 正则
# ---------------------------------------------------------------------------
_WRITE_RE = re.compile(
    r"(?i)(?<![a-z])(?:drop|update|delete|insert|alter|truncate|create|grant|revoke)(?![a-z])"
    r"|修改|更改|改成|改为|更新|(?<!已)(?<!被)删除|删掉|插入|新增|改一下|改会员|改数据"
)
_NON_SQL_RES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (_WRITE_RE, "safety", "抱歉，我只支持只读查询，不能执行修改/更新/删除/插入等写操作。"),
    (re.compile(r"你能做什么|你都能做些什么|能做些什么|都能做些什么|能干什么|你会做什么|你是谁"),
     "capability", "我可以把自然语言问题转换成只读 SQL 并查询数据仓库，例如按品类/品牌/大区/会员等级统计销售额、订单数、客户数。"),
    (re.compile(r"联系客服|人工客服|联系人工|客服|登录不上|账号"),
     "support", "该问题与数据查询无关，请联系人工客服处理；我可以继续帮你做数据查询。"),
    (re.compile(r"解释|定义|怎么算|怎么算出来|如何计算|什么意思|含义"),
     "definition", "指标定义属于说明类问题，我无法用 SQL 回答；可直接问我数据结果（如“各品类销售额是多少”）。"),
    (re.compile(r"写.*代码|Python|python|SQL代码|sql代码"),
     "code_write", "我不能编写代码，只能回答数据查询问题；请描述要统计的指标、维度和时间范围。"),
    (re.compile(r"有哪些表|数据库.*表|列一下.*表|表结构|有哪些字段|数据库结构"),
     "schema_list", "我无法直接列举数据库表结构，只能回答具体的数据查询问题。"),
    (re.compile(r"翻译"),
     "translation", "我不能做翻译任务，只能回答数据查询问题。"),
    (re.compile(r"为什么我查到|为什么.*(?:不一样|不同|不一致|差异)|多久更新|更新频率|数据来源|怎么处理"),
     "meta_question", "这是使用/运维类问题，无法用 SQL 回答；请联系管理员或使用帮助文档，我可以继续帮你查数据。"),
    (re.compile(r"你觉得|你认为|你的看法|最有前途"),
     "opinion", "我不能表达主观判断，只能基于数据仓库做事实性查询。"),
    (re.compile(r"唱|唱腔|写一首|写.*诗|写.*故事|笑话|画成图|画一|编.*故事"),
     "out_of_scope", "该问题超出数据查询范围，我只能查询数据仓库中的指标与维度。"),
)

# ---------------------------------------------------------------------------
# 纯社交短句（寒暄 / 致谢 / 自我介绍 / 告别）—— D0R2-3
#
# 严格边界（判 non_sql=greeting 的**全部**必要条件，缺一不可）：
# 1) 整句基本等于社交语：先剥除标点/语气词/空白（呀 啊 哦 呢 哈 啦 吧 嘛 与
#    、。！？~～ ，,.!? 和空格），剩余文本必须能被社交词表**完整**切分（拼接后无残余）；
#    允许“问候 + 标点/语气词”结尾（“你好呀。”“您好！”），也允许“问候 + 感谢/告别”
#    组合（“谢谢，再见”）。
# 2) 句中命中 _METRIC_RE / _DIMENSION_RE / _TIME_RE 或任一业务名词 → 一律不判寒暄，
#    继续走既有业务判定（防止“寒暄前缀 + 业务内容”被拦成 non_sql）。
# 3) 原始文本长度上限 _SOCIAL_MAX_LEN：超长句子不按寒暄处理（不作为缺陷，属未覆盖边界）。
#
# 社交词表与剥除字符集是**正面白名单**：不在表内的句子（含新造寒暄）不会被误判为寒暄，
# 而只要整句由表内词组合而成即成立，不依赖具体问句/题号。
_SOCIAL_FILLER_RE = re.compile(r"[\s，。！？、,.!?~～呀啊哦呢哈啦吧嘛]")
_SOCIAL_MAX_LEN = 30
_SOCIAL_TOKENS: tuple[str, ...] = tuple(sorted(
    (
        "你好", "您好", "大家好", "嗨", "hi", "hello", "在吗", "在不在",
        "早上好", "上午好", "中午好", "下午好", "晚上好", "晚安", "早安",
        "谢谢", "多谢", "感谢", "辛苦了",
        "再见", "拜拜", "bye",
        "你是谁", "你叫什么", "介绍一下你自己", "你能做什么",
    ),
    key=len,
    reverse=True,
))
# 业务名词反向保护：即便句子里只含“谢谢/你好”，只要出现这些词就不算社交短句。
_SOCIAL_BUSINESS_RE = re.compile(
    r"销售额|销售|订单|客户|商品|产品|品类|品牌|会员|大区|省份|金额|数量|库存|利润"
    r"|趋势|报表|数据|看板|占比|排名|统计|查询|分析"
)
_SOCIAL_MESSAGE = (
    "你好，我是数据查询助手，可以把自然语言问题转换成只读 SQL 并查询数据仓库，"
    "例如“各品类销售额是多少”。"
)

_AMBIGUITY_RE = re.compile(
    r"差多少|差距|相差|差在哪|卖得最好|卖得最多|谁更能买|更能买|谁买得多"
    r"|平均花多少钱|平均花多少|人均花多少钱|比较重要|哪些客户比较重要"
)
_AMBIGUITY_GENERIC_RE = re.compile(r"同比|环比")

_DEFAULT_TRIGGER_RE = re.compile(r"表现|情况|怎么样|如何|走势|趋势|规模|活跃|上限|下限|大概|大致|水平")
# 全局业务范围：出现这些词说明问的是“大盘/整体生意”，默认口径（销售额+当季）可直接套用
_GLOBAL_SCOPE_RE = re.compile(r"整体|总体|大盘|全局|全体|生意|经营|业绩|毛利|利润|盈利")
# 最高级/比较级：没有指标词时无法确定“比什么、按什么排”，属真歧义
_SUPERLATIVE_RE = re.compile(r"最好|最强|最差|最火|最热|最佳|更好|更划算|更值得|更便宜|最高|最低")
# 比较结构：没有指标词时无法确定比较口径
_COMPARISON_RE = re.compile(r"对比|相比|比一下|比一比|跟.{0,6}比|和.{0,6}比")
# 口径指代：无历史口径说明时属真歧义
_CALIBER_REFERENCE_RE = re.compile(r"那个口径|这个口径|按老规矩|按之前|那个指标")
_METRIC_RE = re.compile(
    r"销售额|销售总额|订单金额|消费总额|消费金额|消费额|金额|客单价|平均每笔|人均"
    r"|订单量|订单数|订单笔数|下单次数|下单客户|客户数|客户人数|人数|销量|销售件数|件数"
    r"|购买量|购买数量|数量|次数|平均|总额|占比|利润|收入|最高|最低|上限|下限"
    r"|前\s*\d+|top\s*\d+|排名|多少笔|多少件|多少名|多少位|多少人|多少钱"
)
_DIMENSION_RE = re.compile(
    r"品类|类目|品牌|会员等级|等级|大区|区域|地区|省份|性别|客户|顾客|商品|产品|月份|各月|每天|按天"
)
_TIME_RE = re.compile(
    r"\d{4}\s*年|第[一二三四]季度|季度|月份|本月|这个月|上个月|今年|去年|近[一二三四五六七八九十\d]+天|\d{1,2}\s*月"
)
_ANSWER_INTENT_RE = re.compile(
    r"属于|对应|是哪个|哪个大区|哪个省份|哪些|哪几个|列出|给出|分别|都有谁|是谁|是什么|查询|展示|显示|明细|排行|排名|前\s*\d+|top"
)

# 显式实体标记（“X这个品牌 / X这品类 / X会员等级 / 客户X / X省”）：比纯 pattern 更强的
# 显式信号。正则保留但收窄 —— 略过通用词/指代词/最高级描述词，避免“表现最好的那个”被当作品牌取值。
_EXPLICIT_VALUE_RES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"([\u4e00-\u9fa5A-Za-z0-9]{1,20}?)(?:这个)?品牌"), "brand"),
    (re.compile(r"([\u4e00-\u9fa5A-Za-z0-9]{1,20}?)(?:这个)?(?:品类|类目)"), "category"),
    (re.compile(r"([\u4e00-\u9fa5A-Za-z0-9]{1,10}?)(?:会员|会员等级)"), "member_level"),
    (re.compile(r"客户\s*([\u4e00-\u9fa5]{2,4})(?=$|的|在|，|,|\s|\d)"), "customer_name"),
    (re.compile(r"([\u4e00-\u9fa5]{2,6}?(?:省|市|自治区))"), "province"),
    # N08-001 通用修复：捕获“<具体商品名> 这款/这个 商品/产品”的作者显式商品指称。
    # 仅匹配带指示词的“这个/这款商品|产品”结构，不把“哪些商品/类商品”泛词当取值。
    (re.compile(r"([\u4e00-\u9fa5A-Za-z0-9][\u4e00-\u9fa5A-Za-z0-9.\-]*(?:\s+[\u4e00-\u9fa5A-Za-z0-9.\-]+){0,4})\s*(?:这款|这个|该款|这种|这类|那款|那件)\s*(?:商品|产品)"), "product_name"),
)

_PROBE_STOPWORDS = {
    "哪些", "哪个", "各种", "所有", "这些", "那些", "什么", "这个", "那个", "各", "该", "本",
    "品牌", "会员", "客户", "商品", "产品", "品类", "类目", "会员等级",
}
_PROBE_VALUE_PREFIXES = (
    "再换成", "换成", "改为", "改成", "再看看", "再看", "看看",
    "帮我看一下", "帮我看下", "帮我", "看一下", "看下", "查看", "查一下", "查询", "查下",
    "统计一下", "统计", "分析一下", "分析", "了解一下", "了解", "关于", "在买过", "买过",
    "我要看", "我想看", "我想知道", "想知道", "想看", "请问一下", "那", "这",
)
# 捕获到的取值里若含这些通用词/指代词/描述词，说明它是“最好的那个/等级这块/各品类”等描述而非具体取值
_PROBE_VALUE_REJECT_RE = re.compile(
    r"哪些|哪个|什么|各|每|全部|所有|商品|品类|类目|品牌|会员|客户|销售额|销售总额|金额|排名|前\s*\d+|高于|低于|平均|按"
    r"|最好|最差|最强|最火|最热|最佳|更好|更划算|更值得|更便宜|最高|最低"
    r"|这个|那个|这些|那些|整体|表现|情况|水平|趋势|这块|那块|方面|几|哪|的|地区|大区"
)

_METRIC_ASSUMPTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"客户规模|客户数|下单客户|客户人数|多少位客户|客户数量"), "下单客户数=COUNT(DISTINCT customer_id)"),
    (re.compile(r"上限|最高单笔|最大金额"), "最高单笔订单金额=MAX(order_amount)"),
    (re.compile(r"订单量|订单数|订单笔数|下单次数|多少笔订单|订单数量|活跃"), "订单笔数=COUNT(*)"),
    (re.compile(r"销售件数|多少件|购买件数|卖了多少件|销量"), "销售件数=SUM(order_quantity)"),
)


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _province_stem(value: str) -> str:
    return re.sub(r"(省|市|自治区)$", "", value or "")


def _catalog_contains(column_hint: str, value: str, catalog: dict[str, list[str]]) -> bool:
    values = catalog.get(column_hint) or []
    if column_hint == "province":
        stem = _province_stem(value)
        return any(value == item or (len(stem) >= 2 and stem == _province_stem(item)) for item in values)
    return value in values


def _strip_probe_prefix(value: str) -> str:
    """去掉取值前误捕获的动词/引导词（如“看一下特斯拉”→“特斯拉”）。"""
    changed = True
    while changed:
        changed = False
        for prefix in _PROBE_VALUE_PREFIXES:
            if value.startswith(prefix) and len(value) > len(prefix):
                value = value[len(prefix):]
                changed = True
    return value


def _explicit_value_probes(text: str) -> list[dict]:
    """按“显式实体标记”召回取值；通用词/指代词/最高级描述词一律丢弃。"""
    probes: list[dict] = []
    for pattern, column_hint in _EXPLICIT_VALUE_RES:
        for match in pattern.finditer(text):
            value = _strip_probe_prefix(_clean_text(match.group(1)))
            if len(value) < 2 or value in _PROBE_STOPWORDS:
                continue
            if _PROBE_VALUE_REJECT_RE.search(value):
                continue
            if any(item["value"].lower() == value.lower() for item in probes):
                continue
            probes.append({"column_hint": column_hint, "value": value})
    return probes


def _router_candidates(text: str, catalog: dict[str, list[str]]) -> list[dict]:
    """取值候选：entity_values 召回（catalog/gazetteer/pattern）+ 收窄后的显式实体标记。"""
    candidates = extract_entity_candidates(text, catalog)
    seen = {str(item.get("value") or "").lower() for item in candidates}
    for probe in _explicit_value_probes(text):
        if probe["value"].lower() in seen:
            continue
        candidates.append({
            "value": probe["value"],
            "column_hint": probe["column_hint"],
            "source": "explicit",
            "confidence": "must_bind",
        })
        seen.add(probe["value"].lower())
    return candidates


def _unbound_must_bind(candidates: list[dict], catalog: dict[str, list[str]]) -> dict | None:
    """返回第一个“must_bind 且不在目录内”的候选（目录内取值无需再探测）。"""
    for item in candidates:
        if str(item.get("confidence") or "") != "must_bind":
            continue
        hint = str(item.get("column_hint") or "")
        value = str(item.get("value") or "")
        if not hint or not value:
            continue
        if _catalog_contains(hint, value, catalog):
            continue
        return {"column_hint": hint, "value": value}
    return None


def _is_ambiguous(text: str) -> bool:
    if _AMBIGUITY_GENERIC_RE.search(text):
        return True
    if "贡献" in text and "销售" not in text:
        return True
    return bool(_AMBIGUITY_RE.search(text))


def _default_assumption_for(text: str) -> str:
    for pattern, assumption in _METRIC_ASSUMPTIONS:
        if pattern.search(text):
            return f"{assumption}，时间=2025-01-01~2025-03-31"
    return DEFAULT_ASSUMPTION


def _match_non_sql(text: str) -> dict | None:
    for pattern, kind, message in _NON_SQL_RES:
        if pattern.search(text):
            return {"behavior": "non_sql", "message": message, "non_sql_kind": kind}
    return None


def _social_remainder(text: str) -> str:
    """剥除标点/语气词/空白并小写化，返回用于词表切分的剩余文本。"""
    return _SOCIAL_FILLER_RE.sub("", text or "").lower()


def is_pure_social(text: str) -> bool:
    """整句是否基本等于社交语（寒暄/致谢/自我介绍/告别），见顶部严格边界说明。"""
    raw = _clean_text(text)
    if not raw or len(raw) > _SOCIAL_MAX_LEN:
        return False
    # 反向保护：任何指标/维度/时间/业务名词命中，一律不判社交短句。
    if (_SOCIAL_BUSINESS_RE.search(raw) or _METRIC_RE.search(raw)
            or _DIMENSION_RE.search(raw) or _TIME_RE.search(raw)):
        return False
    rest = _social_remainder(raw)
    if not rest:
        return False
    matched = False
    while rest:
        for token in _SOCIAL_TOKENS:  # 已按长度降序，优先匹配最长词
            if rest.startswith(token):
                rest = rest[len(token):]
                matched = True
                break
        else:
            return False  # 有残余文本 → 不是“整句基本等于社交语”
    return matched


def _match_greeting(text: str) -> dict | None:
    """纯社交短句 → non_sql(greeting)；不满足严格边界返回 None。"""
    if not is_pure_social(text):
        return None
    return {"behavior": "non_sql", "message": _SOCIAL_MESSAGE, "non_sql_kind": "greeting"}


def _clarify() -> dict:
    return {"behavior": "clarify", "clarify_question": DEFAULT_CLARIFY_QUESTION,
            "message": DEFAULT_CLARIFY_QUESTION}


def _default(text: str) -> dict:
    assumption = _default_assumption_for(text)
    return {"behavior": "default", "default_assumption": assumption}


def has_prior_context(query: str) -> bool:
    """多轮历史注入（``对话历史：`` + 助手轮）才算有上下文，不是真正的会话状态。"""
    text = query or ""
    return "对话历史：" in text and "助手：" in text


def _prior_context_has_caliber(query: str) -> bool:
    """历史轮里是否已有 SQL 或口径说明，可用于解析“那个口径/按之前”。"""
    if not has_prior_context(query):
        return False
    text = query or ""
    index = text.find("当前问题：")
    history = text[:index] if index >= 0 else text
    return "SQL：" in history or "口径" in history


def pre_route(query: str, catalog: dict[str, list[str]] | None = None, *,
              has_prior_turns: bool = False, has_prior_caliber: bool = False) -> dict | None:
    """规则优先的路由；返回 None 表示规则不确定，交给 LLM。

    多轮历史注入时只看“当前问题：”之后的内容，避免历史里的“改成/删除”等词误触发。
    T06：真实会话历史通过 ``has_prior_turns`` / ``has_prior_caliber`` 传入，不再依赖文本标记；
    旧的 ``对话历史：`` 文本拼接仅作为冻结评测的兼容回退。

    判定优先级（D0-2；D0R2-3 插入纯社交短句）：
    空问题 → non_sql（安全/能力/客服/定义等）→ 纯社交短句（寒暄/致谢/自我介绍/告别）→
    多轮接力（有历史且无指标不得澄清）→ 真歧义（最高级缺指标 / 比较缺口径 / 口径指代无历史）→
    目录外 must_bind 取值待探测 → 可默认模糊 → answer/clarify。

    纯社交短句放在既有 non_sql 之后、真歧义/接力之前：社交语与业务口径无关，先答“我是查询助手”
    比让用户补充指标更合理；但 `is_pure_social` 的反向保护保证真歧义句（“这两家哪个更划算”
    “按那个口径再算一下”）与业务问句不会被抢走。
    """
    text = _clean_text(current_question(query))
    if not text:
        return {"behavior": "clarify", "clarify_question": "请提供具体的数据查询问题。",
                "message": "请提供具体的数据查询问题。"}

    non_sql = _match_non_sql(text)
    if non_sql:
        return non_sql

    greeting = _match_greeting(text)
    if greeting:
        return greeting

    # T13：L16 外部口径冲突种子优先 clarify（如 销售额 vs revenue / 退款 / 软删除）
    conflict = detect_metric_conflict_clarify(text)
    if conflict:
        return conflict

    catalog = catalog or {}
    has_metric = bool(_METRIC_RE.search(text))

    # 多轮接力：有历史 + 短问句 + 当前轮没有指标 → 不得重复澄清（接受 answer，
    # 历史里已给出可沿用的口径；判断不出默认口径时也走 answer 让 SQL 复用历史上下文）。
    has_history = has_prior_turns or has_prior_context(query)
    if has_history and is_followup_question(text) and not has_metric:
        return {"behavior": "answer"}

    # 真歧义优先级最高（业务上必须先问清再看数）：
    if _is_ambiguous(text):
        return _clarify()
    if not has_metric and _SUPERLATIVE_RE.search(text):
        return _clarify()
    if not has_metric and _COMPARISON_RE.search(text):
        return _clarify()
    # 口径指代：仅在完全没有指标词时算真歧义；有指标词时指标已确定，可走默认/回答。
    if (not has_metric and _CALIBER_REFERENCE_RE.search(text)
            and not (has_prior_caliber or _prior_context_has_caliber(query))):
        return _clarify()

    candidates = _router_candidates(text, catalog)
    unbound = _unbound_must_bind(candidates, catalog)
    if unbound:
        return {"behavior": "needs_value_check", "value_probe": unbound}

    has_dimension = bool(_DIMENSION_RE.search(text))
    has_time = bool(_TIME_RE.search(text))
    has_default_trigger = bool(_DEFAULT_TRIGGER_RE.search(text))
    has_global_scope = bool(_GLOBAL_SCOPE_RE.search(text))
    has_answer_intent = bool(_ANSWER_INTENT_RE.search(text))

    # 可默认模糊：只要命中默认触发词，并且有可落地的默认口径（指标/维度/时间/全局业务范围），
    # 一律 default；只有“仅有弱触发词、没有任何可默认落点”时才澄清（如“看下销售情况”）。
    if has_default_trigger:
        if has_metric or has_dimension or has_time or has_global_scope:
            return _default(text)
        return _clarify()

    if not has_metric:
        if has_answer_intent:
            return {"behavior": "answer"}
        return _clarify()

    return {"behavior": "answer"}


# ---------------------------------------------------------------------------
# LLM 兜底
# ---------------------------------------------------------------------------
def _render_catalog(catalog: dict[str, list[str]]) -> str:
    labels = {
        "brand": "品牌", "category": "商品品类", "member_level": "会员等级", "province": "省份",
        "region_name": "大区", "customer_name": "客户姓名", "product_name": "商品名称",
    }
    lines = []
    for key, label in labels.items():
        values = catalog.get(key) or []
        lines.append(f"- {label}（{key}）：{'、'.join(values) if values else '（空）'}")
    return "\n".join(lines)


def parse_llm_result(raw: str, query: str) -> dict:
    """解析 LLM 行为 JSON；结构不合法时抛异常，由调用方 fallback。"""
    text = (raw or "").strip()
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"no json object in raw: {raw!r}")
    data = json.loads(text[start:end + 1])

    behavior = str(data.get("behavior") or "").strip()
    if behavior not in BEHAVIORS:
        raise ValueError(f"unsupported behavior: {behavior!r}")

    result: dict = {"behavior": behavior}
    message = data.get("message")
    if message:
        result["message"] = str(message)

    if behavior == "clarify":
        result["clarify_question"] = str(data.get("clarify_question") or message or DEFAULT_CLARIFY_QUESTION)
        result["message"] = result["clarify_question"]
    elif behavior == "default":
        result["default_assumption"] = str(data.get("default_assumption") or _default_assumption_for(query))
    elif behavior == "needs_value_check":
        probe = data.get("value_probe") or {}
        column_hint = str(probe.get("column_hint") or "").strip()
        value = str(probe.get("value") or "").strip()
        if not column_hint or not value:
            logger.warning(f"行为路由 LLM 返回 needs_value_check 但缺少 value_probe，降级 answer: {raw!r}")
            return {"behavior": "answer"}
        result["value_probe"] = {"column_hint": column_hint, "value": value}
    elif behavior == "non_sql":
        result["message"] = str(message or "该问题无法用 SQL 回答，请描述具体的数据查询需求。")
    elif behavior == "answer":
        result = {"behavior": "answer"}
    return result


async def _llm_route(query: str, catalog: dict[str, list[str]]) -> tuple[dict, dict]:
    try:
        prompt = PromptTemplate(template=load_prompt("behavior_router"), input_variables=["query", "catalog"])
        chain = prompt | llm | StrOutputParser()
        raw = await chain.ainvoke({"query": current_question(query), "catalog": _render_catalog(catalog)})
        result = parse_llm_result(raw, current_question(query))
        return result, {"source": "llm", "raw": raw}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"行为路由 LLM 解析失败，fallback answer: {e}")
        return {"behavior": "answer"}, {"source": "llm_fallback", "error": str(e)}


async def behavior_router(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    start = time.perf_counter()
    emit("node_start", step_id="behavior_router", tool_name="behavior_router",
         behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"))
    writer = runtime.stream_writer
    writer({"stage": "行为路由"})

    query = state["query"]
    catalog: dict[str, list[str]] = {}
    try:
        catalog = await runtime.context["dw_mysql_repository"].get_dimension_catalog()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"维度值目录读取失败，规则按无目录运行: {e}")

    state_has_history = bool(state.get("messages") or state.get("previous_sql") or state.get("previous_query"))
    legacy_history = has_prior_context(query)
    has_history = state_has_history or legacy_history
    followup_carry = bool(
        state.get("followup_carry")
        or (has_history and is_followup_carry(current_question(query)))
    )
    has_prior_caliber = bool(
        state.get("previous_sql")
        or state.get("previous_behavior") in ("answer", "default")
        or state.get("previous_default_assumption")
        or _prior_context_has_caliber(query)
    )
    result = pre_route(query, catalog, has_prior_turns=has_history, has_prior_caliber=has_prior_caliber)
    raw: dict
    if result is None:
        result, raw = await _llm_route(query, catalog)
    else:
        raw = {"source": "rule", "result": result}

    behavior = result.get("behavior") or "answer"
    message = result.get("message")
    if behavior in ("clarify", "non_sql") and message:
        writer({"message": message})

    emit("node_end", step_id="behavior_router", tool_name="behavior_router",
         behavior=behavior, output_guard_blocked=False, duration_ms=elapsed_ms(start),
         source=(raw.get("source") if isinstance(raw, dict) else None),
         has_value_probe=bool(result.get("value_probe")),
         followup_carry=followup_carry,
         status="ok")
    return {
        "behavior": behavior,
        "message": message,
        "clarify_question": result.get("clarify_question"),
        "default_assumption": result.get("default_assumption"),
        "value_probe": result.get("value_probe"),
        # entity_candidates 保持 D0-1 口径（entity_values 召回）；显式标记取值只用于 value_probe
        "entity_candidates": extract_entity_candidates(current_question(query), catalog),
        "behavior_context": {
            "behavior": behavior,
            "default_assumption": result.get("default_assumption"),
            "conflict_id": result.get("conflict_id"),
        },
        "behavior_raw": raw,
        "followup_carry": followup_carry,
    }
