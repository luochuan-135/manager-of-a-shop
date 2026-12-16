import re
import time

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.history import render_history_block
from app.agent.llm import llm
from app.agent.time_context import resolve_time_scope, sql_has_time_scope
from app.agent.observability import classify_error, elapsed_ms, emit, redact_text
from app.agent.schema_renderer import render_schema
from app.agent.sql_column_guard import check_sql, format_violations, normalize_order_by, order_by_preserved
from app.agent.state import DataAgentState
from app.config.app_config import app_config
from app.core.logging import logger
from app.prompt.prompt_loader import load_prompt


def _clean_sql(text: str) -> str:
    """去掉 Markdown 代码块围栏、首尾空白与末尾分号。"""
    sql = (text or "").strip()
    sql = re.sub(r"^```[a-zA-Z]*\s*", "", sql)
    sql = re.sub(r"\s*```$", "", sql)
    return sql.strip().rstrip(";").strip()


RETRY_INSTRUCTION = "只输出一条可执行 SELECT，不要任何解释性文字或 Markdown 说明。"
_EXAMPLES_COMPONENT_RE = re.compile(r"\n?【示例】.*?(?=\n(?:【|用户查询如下：)|\Z)", re.S)


def strip_prompt_examples(template: str) -> str:
    """T18：移除 generate_sql.prompt 的「示例」组件（用于 baseline A/B 臂，不改 prompt 文件）。"""
    return _EXAMPLES_COMPONENT_RE.sub("\n", template or "").strip() + "\n" if template else ""


def build_query_with_default(query: str, default_assumption: str | None) -> str:
    """default 行为下把“默认口径”追加到传给 prompt 的 query；无默认口径时原样返回。"""
    assumption = (default_assumption or "").strip()
    if not assumption:
        return query
    return f"{query}\n默认口径：{assumption}"


def build_prompt_query(query: str, default_assumption: str | None, retry: bool = False,
                       history_block: str = "") -> str:
    """构造传给 generate_sql prompt 的 query；仅自愈重生成时追加“只输出 SELECT”约束。"""
    prompt_query = build_query_with_default(query, default_assumption)
    history_block = (history_block or "").strip()
    if history_block:
        prompt_query = f"{prompt_query}\n{history_block}"
    if retry:
        prompt_query = f"{prompt_query}\n{RETRY_INSTRUCTION}"
    return prompt_query


async def _invoke_repair_prompt(query: str, sql: str, violations: list[str], table_infos) -> str | None:
    """调用一次修复 prompt；结果非法或调用失败时返回 None（保留原 SQL，只修复一次）。"""
    try:
        prompt = PromptTemplate(template=load_prompt("repair_sql_columns"),
                                input_variables=["query", "sql", "violations", "table_infos"])
        chain = prompt | llm | StrOutputParser()
        raw = await chain.ainvoke({
            "query": query,
            "sql": sql,
            "violations": "\n".join(f"- {item}" for item in violations),
            "table_infos": table_infos,
        })
        repaired_sql = _clean_sql(raw)
        if repaired_sql and repaired_sql.lstrip().upper().startswith(("SELECT", "WITH")):
            logger.info(f"输出列守卫修复前 SQL: {sql}")
            return repaired_sql
        logger.warning(f"输出列守卫修复结果非法，保留原 SQL: {raw!r}")
    except Exception as e:
        logger.error(f"输出列守卫修复失败，保留原 SQL: {e}")
    return None


async def repair_sql_columns_once(query: str, sql: str, violations: list[str], table_infos) -> dict:
    """一次修复尝试 + ORDER BY 不变式校验。

    返回 ``{"accepted", "rejected", "repaired_sql", "remaining_violations"}``；
    ORDER BY 的排序键/顺序/ASC-DESC 任一变化即拒绝修复，保留原 SQL。
    """
    repaired_sql = await _invoke_repair_prompt(query, sql, violations, table_infos)
    if not repaired_sql:
        return {"accepted": False, "rejected": "invalid_sql", "repaired_sql": None,
                "remaining_violations": list(violations)}

    before_order_by = normalize_order_by(sql)
    after_order_by = normalize_order_by(repaired_sql)
    if not order_by_preserved(sql, repaired_sql):
        logger.warning(f"输出列守卫修复被拒绝(order_by_changed)：原 ORDER BY={before_order_by!r}，"
                       f"修复后 ORDER BY={after_order_by!r}，保留原 SQL")
        return {"accepted": False, "rejected": "order_by_changed", "repaired_sql": repaired_sql,
                "remaining_violations": list(violations)}

    remaining = format_violations(check_sql(query, repaired_sql))
    return {"accepted": True, "rejected": None, "repaired_sql": repaired_sql,
            "remaining_violations": remaining}


async def generate_sql(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    start = time.perf_counter()
    emit("node_start", step_id="generate_sql", tool_name="generate_sql",
         behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"),
         retry=int(state.get("output_guard_retries") or 0))
    writer = runtime.stream_writer
    writer({"stage": "生成SQL"})

    table_infos = state["table_infos"]
    metric_infos = state["metric_infos"]
    date_info = state["date_info"]
    db_info = state["db_info"]
    query = state["query"]
    # D2-1 v3：仅当守卫首次拦截后重生成时，追加“只输出 SELECT”约束（不改 prompt 文件）
    retry = int(state.get("output_guard_retries") or 0) >= 1
    if retry:
        logger.info("SQL 输出守卫首次拦截，触发一次重生成")
    history_block = render_history_block(state) if state.get("followup_carry") else ""
    prompt_query = build_prompt_query(query, state.get("default_assumption"), retry=retry,
                                      history_block=history_block)
    repair_query = f"{query}\n{history_block}" if history_block else query

    try:
        template = load_prompt("generate_sql")
        if app_config.ablation.skip_prompt_examples:
            template = strip_prompt_examples(template)
        prompt = PromptTemplate(template=template,
                                input_variables=["table_infos", "metric_infos", "date_info", "db_info"])
        output_parser = StrOutputParser()
        chain = prompt | llm | output_parser

        render_mode = app_config.generation.schema_render_mode
        max_examples = app_config.generation.max_examples
        schema_text = render_schema(table_infos, mode=render_mode, max_examples=max_examples)
        logger.info(f"Schema 渲染: mode={render_mode}, max_examples={max_examples}, schema_chars={len(schema_text)}")

        result = await chain.ainvoke(
            {"table_infos": schema_text, "metric_infos": metric_infos, "date_info": date_info, "db_info": db_info,
             "query": prompt_query})

        sql = result
        inherited_scope = resolve_time_scope(state, query)
        time_retry = False
        if inherited_scope.inherited and not sql_has_time_scope(sql, inherited_scope):
            time_retry = True
            logger.warning(
                f"时间继承缺失：当前问题未指定时间，需沿用 date_id BETWEEN "
                f"{inherited_scope.start} AND {inherited_scope.end}，触发一次强制重生成"
            )
            retry_query = (
                f"{prompt_query}\n"
                f"【时间继承强制约束】当前问题未指定时间，生成 SQL 必须在 WHERE 中保留时间过滤："
                f"date_id BETWEEN {inherited_scope.start} AND {inherited_scope.end}；"
                f"禁止省略上一轮时间范围。"
            )
            result = await chain.ainvoke(
                {"table_infos": schema_text, "metric_infos": metric_infos, "date_info": date_info, "db_info": db_info,
                 "query": retry_query})
            sql = result
        repaired = False
        rejected = ""
        remaining: list[str] = []

        violations = format_violations(check_sql(query, sql))
        if violations:
            logger.warning(f"输出列守卫违规({len(violations)}): {' | '.join(violations)}; SQL: {sql}")
            outcome = await repair_sql_columns_once(repair_query, sql, violations, table_infos)
            if outcome["accepted"]:
                sql = outcome["repaired_sql"]
                repaired = True
                remaining = list(outcome["remaining_violations"])
                logger.info(f"输出列守卫已修复，残留违规({len(remaining)}): {' | '.join(remaining) or '无'}; "
                            f"SQL: {sql}")
            else:
                rejected = outcome["rejected"] or ""
                logger.warning(f"输出列守卫修复未被采纳({rejected})，保留原 SQL")

        logger.info(f"生成SQL: {sql}")
        patch = {
            "sql": sql,
            "sql_guard_violations": violations,
            "sql_guard_repaired": repaired,
            "sql_guard_remaining": remaining,
            "sql_guard_repair_rejected": rejected,
        }
        if retry:
            patch["output_guard_retry_done"] = True
        emit("node_end", step_id="generate_sql", tool_name="generate_sql",
             behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"),
             duration_ms=elapsed_ms(start), status="ok", retry=retry, time_retry=time_retry,
             sql=redact_text(sql), guard_violations=len(violations),
             guard_repaired=repaired, guard_rejected=rejected or None)
        return patch
    except Exception as e:
        emit("node_end", step_id="generate_sql", tool_name="generate_sql",
             behavior=state.get("behavior"), output_guard_blocked=state.get("output_guard_blocked"),
             duration_ms=elapsed_ms(start), status="error", error_code=classify_error(e))
        logger.error(f"生成SQL失败: {e}")
        raise
