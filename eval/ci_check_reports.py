#!/usr/bin/env python3
"""轻量报告校验器（CI 用）：只读台账与报告，不启动任何服务。

判定口径（仅 0/1 两种退出码）：
  1. 台账不存在 / JSON 解析失败 / 无有效记录         -> 1
  2. 最新有效记录 verdict == "red"                    -> 1
  3. 台账顶层 rolling_window.healthy == false          -> 1
  4. 其余（含 rolling_window 缺失）                    -> 0

注意：本脚本不重算门禁、不写任何文件、不跑 holdout、不连 docker/端口。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

DEFAULT_LEDGER = Path("eval/reports/D2R2L_DAYS.json")
DEFAULT_REPORTS_DIR = Path("eval/reports")


def _load_json(path: Path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def _is_effective(row) -> bool:
    """有效记录：invalidated != true 且 counts_toward_window != false。"""
    if not isinstance(row, dict):
        return False
    if row.get("invalidated") is True:
        return False
    if row.get("counts_toward_window") is False:
        return False
    return True


def _effective_date(row):
    """优先 scheduled_date，缺失回退 date。"""
    value = row.get("scheduled_date") or row.get("date")
    return str(value).strip() if value is not None else ""


def _date_sort_key(value: str, index: int):
    """合法 ISO 日期按日期排序；非法/缺失排最后；同日按出现顺序（后者更新）。"""
    text = value[:10]
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d")
    except (ValueError, TypeError):
        return (0, 0, 0, 0, 0, index)
    return (1, parsed.year, parsed.month, parsed.day, 0, index)


def _resolve_report_path(report: str, reports_dir: Path):
    """记录里的 report 可能是仓库相对路径（eval/reports/x.json），按 basename 兜底。"""
    text = str(report).strip()
    if not text:
        return None
    candidates = [Path(text), reports_dir / Path(text).name]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _describe_known_fails(row, reports_dir: Path) -> str:
    """从最新有效记录对应的报告读取 known_fails；只做展示，不参与判定。"""
    report = row.get("report")
    if not report:
        return "known_fails：无法判定（记录未提供 report 字段）"
    path = _resolve_report_path(report, reports_dir)
    if path is None:
        return f"known_fails：无法判定（报告不可读：{report}）"
    try:
        payload = _load_json(path)
    except Exception as exc:  # noqa: BLE001 - 只做展示，不因报告问题判红
        return f"known_fails：无法判定（报告解析失败：{exc}）"

    known = payload.get("known_fails")
    if not isinstance(known, dict):
        return "known_fails：无法判定（报告缺少 known_fails 字段）"

    registered = known.get("known_fails")
    registered_count = len(registered) if isinstance(registered, dict) else 0
    hits = known.get("registered_hit") or []
    unregistered = known.get("unregistered") or []
    hits = list(hits) if isinstance(hits, (list, tuple)) else [hits]
    unregistered = (
        list(unregistered) if isinstance(unregistered, (list, tuple)) else [unregistered]
    )

    if not hits and not unregistered:
        return f"known_fails：空（登记 {registered_count} 条 / 命中 0 / 未登记 0）"
    return (
        "known_fails：非空"
        f"（登记 {registered_count} 条；命中 {hits or '无'}；未登记 {unregistered or '无'}）"
    )


def _window_summary(rolling):
    days = rolling.get("days")
    verdicts = rolling.get("verdicts")
    return (
        "rolling_window："
        f"size={rolling.get('size')}；"
        f"days={days}；"
        f"verdicts={verdicts}；"
        f"all_green={rolling.get('all_green')}；"
        f"flaky_max={rolling.get('flaky_max')}；"
        f"healthy={rolling.get('healthy')}"
    )


def _fail(message):
    print(f"[FAIL] {message}")
    return 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="轻量校验每日门禁台账与报告（只读）")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER), help="台账 JSON 路径")
    parser.add_argument("--reports-dir", default=str(DEFAULT_REPORTS_DIR), help="报告目录")
    args = parser.parse_args(argv)

    ledger_path = Path(args.ledger)
    reports_dir = Path(args.reports_dir)

    print("=== 轻量报告校验（daily-gate-light）===")
    print(f"台账：{ledger_path}")

    if not ledger_path.is_file():
        print(f"台账缺失：{ledger_path}")
        return 1

    try:
        payload = _load_json(ledger_path)
    except json.JSONDecodeError as exc:
        print(f"[FAIL] 台账 JSON 非法：{ledger_path}")
        print(f"错误：{exc}")
        return 1
    except OSError as exc:
        print(f"[FAIL] 台账读取失败：{ledger_path}")
        print(f"错误：{exc}")
        return 1

    if not isinstance(payload, dict):
        return _fail("台账顶层结构不是 JSON 对象")

    days = payload.get("days")
    rows = days if isinstance(days, list) else []
    effective = [row for row in rows if _is_effective(row)]
    print(f"有效记录：{len(effective)} 条（invalidated!=true 且 counts_toward_window!=false）")

    if not effective:
        return _fail("无有效记录（invalidated/counts_toward_window 全部被排除），无法判定")

    indexed = []
    for index, row in enumerate(effective):
        indexed.append((_date_sort_key(_effective_date(row), index), row))
    indexed.sort(key=lambda item: item[0], reverse=True)
    latest = indexed[0][1]

    latest_date = _effective_date(latest) or "（缺失）"
    latest_tag = latest.get("tag") or "（缺失）"
    latest_verdict = latest.get("verdict") or "（缺失）"
    print(f"最新有效记录：scheduled_date={latest_date}；tag={latest_tag}；verdict={latest_verdict}")

    rolling = payload.get("rolling_window")
    if isinstance(rolling, dict):
        print(_window_summary(rolling))
    else:
        print("rolling_window 缺失（首次运行后出现），不判红")

    if latest.get("verdict") == "red":
        return _fail(f"最新有效记录为 red（tag={latest_tag}；date={latest_date}；verdict=red）")

    if isinstance(rolling, dict) and rolling.get("healthy") is False:
        return _fail(
            "滚动窗口不健康（healthy=false；"
            f"all_green={rolling.get('all_green')}；flaky_max={rolling.get('flaky_max')}）"
        )

    print(_describe_known_fails(latest, reports_dir))
    print("[PASS] 轻量校验通过（仅代表台账/报告未触发红，不等价于端到端门禁）")
    return 0


if __name__ == "__main__":
    try:
        exit_code = main()
    except Exception:  # noqa: BLE001 - 异常统一转 exit 1，并打印 traceback 摘要
        print("校验器异常（内部错误）：")
        print(traceback.format_exc(limit=3))
        exit_code = 1
    sys.exit(exit_code)
