"""Schema 渲染器（纯函数，无 LLM）。

把状态中的 `table_infos` 渲染成 generate_sql prompt 里的 `{table_infos}` 文本：
- `verbose`：保持原有 `str(table_infos)` 形态，仅按 `max_examples` 裁剪示例；
- `compact`：去掉 Python 字典键名/引号/括号，按“表 → 列”逐行输出，
  保留 name/role/description 与 name/type/role/description/alias/examples。
"""

from __future__ import annotations

import copy
from typing import Any, Iterable

MODES = ("verbose", "compact")
DEFAULT_MODE = "verbose"
DEFAULT_MAX_EXAMPLES = 50


def _truncate_examples(table_infos: Iterable[dict] | None, max_examples: int) -> list[Any]:
    """深拷贝后把每列 examples 截断到 max_examples（不超过则原样保留）。"""
    truncated = copy.deepcopy(list(table_infos or []))
    for table_info in truncated:
        if not isinstance(table_info, dict):
            continue
        for column in table_info.get("columns") or []:
            if not isinstance(column, dict):
                continue
            examples = column.get("examples")
            if isinstance(examples, list) and len(examples) > max_examples:
                column["examples"] = examples[:max_examples]
    return truncated


def _join(values: Any) -> str:
    items = [str(item) for item in (values or [])]
    return ",".join(items) if items else "-"


def _render_compact(table_infos: Iterable[dict] | None, max_examples: int) -> str:
    lines: list[str] = []
    for table_info in _truncate_examples(table_infos, max_examples):
        if not isinstance(table_info, dict):
            lines.append(str(table_info))
            continue
        lines.append(f"表: {table_info.get('name')} ({table_info.get('role')}) - {table_info.get('description')}")
        for column in table_info.get("columns") or []:
            if not isinstance(column, dict):
                lines.append(f"  列: {column}")
                continue
            lines.append(
                f"  列: {column.get('name')}:{column.get('type')}:{column.get('role')} "
                f"{column.get('description')} | 别名:{_join(column.get('alias'))} "
                f"| 示例:{_join(column.get('examples'))}"
            )
    return "\n".join(lines)


def render_schema(table_infos: Iterable[dict] | None, mode: str = DEFAULT_MODE,
                  max_examples: int = DEFAULT_MAX_EXAMPLES) -> str:
    """渲染 table_infos；`verbose` + `max_examples=50` 与旧 `str(table_infos)` 完全一致。"""
    normalized_mode = (mode or DEFAULT_MODE).strip().lower()
    if normalized_mode == "compact":
        return _render_compact(table_infos, max_examples)
    if normalized_mode != "verbose":
        raise ValueError(f"未知的 schema 渲染模式: {mode!r}（可选 {MODES}）")
    return str(_truncate_examples(table_infos, max_examples))
