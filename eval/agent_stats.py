"""B3 每 Agent 效率画像：从 run_eval / run_direct 报告 JSON 聚合 token 与耗时。

用法（在 data-agent 目录下）：
    .venv/Scripts/python.exe eval/agent_stats.py --report eval/reports/b2_final_20261028_191244.json

输出：
    默认写到报告同目录的 `agent_stats_<报告名>.md`，同时打印到 stdout。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

CATEGORY_NOTES = {
    "keyword_extend": "按 prompt 命中「关键词」特征，实测覆盖 取值扩展 + 指标扩展 两类",
    "other": "未命中任何特征的调用；B2/B3 实测为 列关键词扩展（extend_keywords_for_column_recall.prompt 无「关键词」字样）",
}


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(float(value), digits)


def _pick_summary(payload: dict) -> tuple[dict, dict]:
    """兼容 run_eval（rounds[0]）与 run_direct（顶层 summary）两种形态。"""
    rounds = payload.get("rounds") or []
    if rounds:
        summary = rounds[0].get("summary") or {}
        stage_summary = rounds[0].get("stage_summary") or {}
        return summary, stage_summary
    return payload.get("summary") or {}, payload.get("stage_summary") or {}


def build_stats(payload: dict) -> dict:
    meta = payload.get("meta") or {}
    summary, stage_summary = _pick_summary(payload)
    tokens = summary.get("tokens") or {}
    by_category = tokens.get("by_category") or {}
    total_tokens = float(tokens.get("total_total") or 0)

    categories = []
    for name, stats in by_category.items():
        category_total = float(stats.get("total_tokens") or 0)
        categories.append({
            "category": name,
            "calls_mean": stats.get("calls_mean"),
            "input_tokens_mean": stats.get("input_tokens_mean"),
            "output_tokens_mean": stats.get("output_tokens_mean"),
            "total_tokens_mean": stats.get("total_tokens_mean"),
            "total_tokens": int(category_total),
            "share": round(category_total / total_tokens, 4) if total_tokens else None,
        })
    categories.sort(key=lambda item: item["total_tokens"], reverse=True)

    stages = [
        {"stage": name, **stats}
        for name, stats in stage_summary.items()
    ]
    stages.sort(key=lambda item: item.get("mean_ms") or 0, reverse=True)

    return {
        "meta": meta,
        "summary": summary,
        "categories": categories,
        "stages": stages,
        "generate_sql": next((item for item in categories if item["category"] == "generate_sql"), None),
        "top2": categories[:2],
        "total_tokens": total_tokens,
    }


def render_markdown(stats: dict, report_path: Path) -> str:
    meta = stats["meta"]
    summary = stats["summary"]
    tokens = summary.get("tokens") or {}

    lines: list[str] = []
    lines.append(f"# Agent 效率画像（{meta.get('tag', 'unknown')}）")
    lines.append("")
    lines.append(f"- 源报告：`{report_path}`")
    lines.append(f"- split={meta.get('split')}；轮次={meta.get('rounds', 1)}；"
                 f"题目={summary.get('total')}；EA={_fmt(summary.get('ea'), 4)}")
    lines.append(f"- 每题 LLM 调用均值：{_fmt(tokens.get('llm_calls_mean'))}；"
                 f"每题 Token in/out/total 均值：{_fmt(tokens.get('input_mean'), 1)} / "
                 f"{_fmt(tokens.get('output_mean'), 1)} / {_fmt(tokens.get('total_mean'), 1)}")
    lines.append("")
    lines.append("> Token 为模型返回的 usage 口径（非 cl100k 代理）；占比分母为该报告全部调用类别 token 合计。")
    lines.append("")

    lines.append("## 1. 每类调用（每题均值 + 占比）")
    lines.append("")
    lines.append("| 调用类别 | 调用/题 | input/题 | output/题 | total/题 | 合计 token | token 占比 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for item in stats["categories"]:
        share = item["share"]
        share_text = "-" if share is None else f"{share * 100:.1f}%"
        lines.append(
            f"| {item['category']} | {_fmt(item['calls_mean'])} | {_fmt(item['input_tokens_mean'], 1)} | "
            f"{_fmt(item['output_tokens_mean'], 1)} | {_fmt(item['total_tokens_mean'], 1)} | "
            f"{item['total_tokens']} | {share_text} |")
    lines.append("")

    generate_sql = stats.get("generate_sql")
    lines.append("## 2. generate_sql 单列")
    lines.append("")
    if generate_sql:
        share = generate_sql["share"]
        lines.append("| 调用/题 | input/题 | output/题 | total/题 | 合计 token | token 占比 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        lines.append(
            f"| {_fmt(generate_sql['calls_mean'])} | {_fmt(generate_sql['input_tokens_mean'], 1)} | "
            f"{_fmt(generate_sql['output_tokens_mean'], 1)} | {_fmt(generate_sql['total_tokens_mean'], 1)} | "
            f"{generate_sql['total_tokens']} | "
            f"{'-' if share is None else f'{share * 100:.1f}%'} |")
    else:
        lines.append("-（该报告未产出 generate_sql 分项）")
    lines.append("")

    lines.append("## 3. Token Top2 环节")
    lines.append("")
    if not stats["top2"]:
        lines.append("-（无分项数据）")
    for idx, item in enumerate(stats["top2"], start=1):
        share = item["share"]
        lines.append(f"{idx}. **{item['category']}**：{item['total_tokens']} tokens，"
                     f"占 {('-' if share is None else f'{share * 100:.1f}%')}，"
                     f"每题 {_fmt(item['total_tokens_mean'], 1)} tokens / {_fmt(item['calls_mean'])} 次调用")
    lines.append("")

    lines.append("## 4. 阶段耗时（观测值，ms）")
    lines.append("")
    if not stats["stages"]:
        lines.append("-（该报告无 stage_summary）")
    else:
        lines.append("| 阶段 | 出现次数 | mean | P95 |")
        lines.append("| --- | --- | --- | --- |")
        for item in stats["stages"]:
            lines.append(f"| {item['stage']} | {item.get('count')} | "
                         f"{_fmt(item.get('mean_ms'), 1)} | {_fmt(item.get('p95_ms'), 1)} |")
        lines.append("")
        lines.append("> 阶段耗时为相邻 stage 事件的时间差：并行分支（三路召回 / 两路筛选）会互相遮挡，"
                     "只作观测参考，不等同于独占耗时或 LLM 延迟。")
    lines.append("")

    lines.append("## 5. 口径说明")
    lines.append("")
    for category, note in CATEGORY_NOTES.items():
        lines.append(f"- `{category}`：{note}")
    lines.append("- 类别由 prompt 文本特征识别（非节点名），同一 run_id 去重；`correct_sql` / "
                 "`repair_sql_columns` 未触发时计 0。")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="B3 每 Agent 效率画像（读报告 JSON 出 Markdown）")
    parser.add_argument("--report", required=True, help="run_eval / run_direct 报告 JSON 路径")
    parser.add_argument("--out", default=None, help="Markdown 输出路径（默认报告同目录 agent_stats_<名>.md）")
    args = parser.parse_args()

    report_path = Path(args.report)
    if not report_path.exists():
        print(f"[FAIL] 报告不存在: {report_path}")
        return 2
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    stats = build_stats(payload)
    markdown = render_markdown(stats, report_path)

    out_path = Path(args.out) if args.out else report_path.with_name(f"agent_stats_{report_path.stem}.md")
    out_path.write_text(markdown, encoding="utf-8")
    print(markdown)
    print(f"\n[写入] {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
