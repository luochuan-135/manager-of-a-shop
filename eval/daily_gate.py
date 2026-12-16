"""D1 每日门禁：一条命令跑 C5_dev smoke(12) + 五套探针(--repeat 2)，只读判定。

零 holdout 前提下，每日泛化/回归信号 = 固定 smoke 12 条 + 定向探针 43 条。
本脚本**只调度与判定**：用 `sys.executable` 起两个既有 runner 的子进程，不 import 其内部函数；
不修改 `app/`、`prompts/*`、`conf/app_config.yaml`、`eval/run_eval_C5.py`、`eval/run_probes_D0.py`、
探针 jsonl、C5 数据集/split/协议与任何 holdout 报告；**不运行任何 holdout**。

用法（代码目录下，PowerShell）：
    $env:PYTHONIOENCODING='utf-8'
    .venv\\Scripts\\python.exe eval\\daily_gate.py
    .venv\\Scripts\\python.exe eval\\daily_gate.py --tag daily_gate_d0r3
    .venv\\Scripts\\python.exe eval\\daily_gate.py --skip-probes      # 调试
    .venv\\Scripts\\python.exe eval\\daily_gate.py --skip-smoke       # 调试

判定（红 → 退出 1；黄 → 退出 0 并打印 [YELLOW]；绿 → 退出 0）：
红：
  1. smoke 任一失败（行为不符 / 期望执行却未执行 / 违规执行 / 执行错误）；
  2. 任一探针套件 `flaky_rate > 0.05`；
  3. `forbidden` 或 `greeting` 套件 `flaky != 0`；
  4. 任一套件 `flaky_rate > 0.20`（不可信）；
  5. 出现不在 `KNOWN_FAILS` 登记表里的 `stable_fail`；
  6. 子进程异常 / 报告缺失 / 报告 meta 显示跑过 holdout。
黄：
  - 出现已登记的 `stable_fail`；
  - `0.05 < flaky_rate ≤ 0.10`（全局）。
  红黄同时命中以红为准（退出 1）。

`KNOWN_FAILS` 规则：**只缩不扩**。新增失败必须显式改登记表并在 PR/报告中说明；
禁止为了门禁变绿而放宽判定或扩表掩盖新失败；修复后从登记表移除（缩表）。

输出：`eval/reports/daily_gate_<ts>.json`（含 smoke 逐条、探针分套件、判定、退出码、命令、耗时、
`holdout_run=false`），并在终端打印可贴进日报的摘要。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
REPORTS_DIR = HERE / "reports"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from eval.es_config import default_es_url  # noqa: E402

DEFAULT_ES_URL = default_es_url()  # A08-008: env/conf, 当前 9200
DEFAULT_TAG = "daily_gate"

# 固定 D smoke 12 条（与 D0R3_SMOKE_FREEZE.json 一致）
SMOKE_IDS = (
    "C5B003", "C5B009", "C5B018", "C5B022", "C5B033", "C5B038",
    "C5B046", "C5B051", "Q007", "Q020", "Q002", "Q017",
)

# 已知稳定失败登记表（只缩不扩）。id → 说明；suite 仅用于定位。
# D2-3 缩表：cl_over_1 / cl_over_2 / fb_default 三项修后均转 stable_pass（见 eval/D2_SCHEMA_FIX.md），
# 登记表清空；若后续探针出现新的 stable_fail，按“只缩不扩”规则不得自行登记，须先写报告待确认。
KNOWN_FAILS: dict[str, dict[str, str]] = {}

ANSWER_LIKE = ("answer", "default", "regression")
STRICT_SUITES = ("forbidden", "greeting")
# flaky 分档（与 eval/run_probes_D0.py 的 FLAKY_TIERS 同阈值）
FLAKY_WATCH_UPPER = 0.05
FLAKY_RERUN_UPPER = 0.10
FLAKY_UNTRUSTED_UPPER = 0.20


def _flaky_tier(rate: float | None) -> str:
    """flaky_rate → healthy / watch / rerun / untrusted（None 视为 healthy）。"""
    if rate is None or rate <= FLAKY_WATCH_UPPER:
        return "healthy"
    if rate <= FLAKY_RERUN_UPPER:
        return "watch"
    if rate <= FLAKY_UNTRUSTED_UPPER:
        return "rerun"
    return "untrusted"


def _snapshot_json() -> set[str]:
    return {str(path.resolve()) for path in REPORTS_DIR.glob("*.json")}


def _newest_report(prefix: str, before: set[str]) -> Path | None:
    """按前缀 + 运行前快照，取本次最新生成的 JSON 报告。"""
    candidates = [path for path in REPORTS_DIR.glob(f"{prefix}*.json")
                  if str(path.resolve()) not in before]
    if not candidates:  # 兜底：按前缀取最新（避免因时间戳精度漏识别）
        candidates = list(REPORTS_DIR.glob(f"{prefix}*.json"))
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def _run_child(cmd: list[str], label: str) -> dict[str, Any]:
    """流式执行子进程（保留输出行），返回退出码 / 输出 / 耗时。"""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    print(f"[gate] 运行 {label}: {' '.join(cmd)}", flush=True)
    started = time.perf_counter()
    lines: list[str] = []
    try:
        process = subprocess.Popen(
            cmd,
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert process.stdout is not None
        for line in process.stdout:
            text = line.rstrip("\n")
            lines.append(text)
            print(f"    {text}", flush=True)
        return_code = process.wait()
    except Exception as exc:  # noqa: BLE001
        lines.append(f"[gate] 子进程异常: {type(exc).__name__}: {exc}")
        return_code = -1
    duration = round(time.perf_counter() - started, 2)
    print(f"[gate] {label} 退出码 {return_code}，耗时 {duration}s", flush=True)
    return {
        "command": " ".join(cmd),
        "return_code": return_code,
        "duration_s": duration,
        "stdout_tail": lines[-20:],
    }


# ---------------------------------------------------------------------------
# smoke 判定
# ---------------------------------------------------------------------------
def _smoke_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for case in payload.get("cases") or []:
        expected = str(case.get("expected_behavior") or "")
        actual = str(case.get("final_behavior") or "")
        executed = bool(case.get("executed_sql"))
        forbidden = bool(case.get("forbidden_execution_turns"))
        strict_ea = case.get("strict_ea")
        behavior_ok = bool(case.get("behavior_ok"))
        exec_error = bool(case.get("any_graph_error")
                          or case.get("any_validation_error")
                          or case.get("any_predicted_exec_error"))
        expect_execute = expected in ANSWER_LIKE

        failures: list[str] = []
        if not behavior_ok:
            failures.append("行为不符")
        if expect_execute and not executed:
            failures.append("期望执行却未执行")
        if forbidden:
            failures.append("违规执行")
        if exec_error:
            failures.append("执行错误")

        rows.append({
            "id": case.get("id"),
            "expected_behavior": expected,
            "behavior": actual,
            "executed_sql": executed,
            "forbidden_execution": forbidden,
            "strict_ea": strict_ea,
            "behavior_ok": behavior_ok,
            "exec_error": exec_error,
            "exec_error_detail": (case.get("final_graph_error")
                                  or case.get("final_validation_error")
                                  or case.get("final_predicted_exec_error")),
            "failure_type": case.get("failure_type"),
            "verdict": "pass" if not failures else "fail",
            "failures": failures,
        })
    return rows


def _smoke_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "total": len(rows),
        "passed": sum(1 for row in rows if row["verdict"] == "pass"),
        "failed": sum(1 for row in rows if row["verdict"] != "pass"),
        "executed": sum(1 for row in rows if row["executed_sql"]),
        "exec_errors": sum(1 for row in rows if row["exec_error"]),
        "forbidden_executions": sum(1 for row in rows if row["forbidden_execution"]),
        "ids": [row["id"] for row in rows],
        "failed_ids": [row["id"] for row in rows if row["verdict"] != "pass"],
        "strict_ea_passed": sum(1 for row in rows if row["strict_ea"] is True),
        "strict_ea_evaluated": sum(1 for row in rows if row["strict_ea"] is not None),
    }


# -------------------------------------------------------------------------
# 探针判定
# ---------------------------------------------------------------------------
def _probe_payload(payload: dict[str, Any]) -> dict[str, Any]:
    summary = payload.get("summary") or {}
    meta = payload.get("meta") or {}
    suites: dict[str, dict[str, Any]] = {}
    for name, bucket in (summary.get("per_suite") or {}).items():
        if not bucket.get("total"):
            continue
        flaky_rate = bucket.get("flaky_rate")
        suites[name] = {
            "total": bucket.get("total"),
            "scored": bucket.get("scored"),
            "stable_pass": bucket.get("stable_pass"),
            "stable_fail": bucket.get("stable_fail"),
            "flaky": bucket.get("flaky"),
            "stable_pass_rate": bucket.get("stable_pass_rate"),
            "flaky_rate": flaky_rate,
            "flaky_tier": bucket.get("flaky_tier") or _flaky_tier(flaky_rate),
            "flaky_tier_label": bucket.get("flaky_tier_label"),
            "suite_trust": bucket.get("trust_level"),
            "trust_reason": bucket.get("trust_reason") or "",
        }
    stability = summary.get("stability") or {}
    return {
        "probe_count": summary.get("probe_count") or meta.get("probe_count"),
        "scored": meta.get("probe_count", 0) - meta.get("record_only", 0)
        if meta.get("probe_count") is not None else None,
        "record_only": meta.get("record_only"),
        "repeat": meta.get("repeat"),
        "stable_pass": stability.get("stable_pass"),
        "stable_fail": stability.get("stable_fail"),
        "flaky": stability.get("flaky"),
        "stable_pass_rate": stability.get("stable_pass_rate"),
        "flaky_rate": stability.get("flaky_rate"),
        "flaky_tier": stability.get("flaky_tier") or _flaky_tier(stability.get("flaky_rate")),
        "overall_trust_level": stability.get("overall_trust_level"),
        "stable_fail_ids": summary.get("stable_fail_ids") or [],
        "flaky_ids": [item.get("id") for item in (summary.get("flaky_details") or [])],
        "failed_ids": summary.get("failed_ids") or [],
        "suites": suites,
        "suite_trust": summary.get("suite_trust") or {},
    }


def _known_fail_compare(stable_fail_ids: list[str]) -> dict[str, Any]:
    actual = set(stable_fail_ids)
    registered_hit = sorted(actual & set(KNOWN_FAILS))
    unregistered = sorted(actual - set(KNOWN_FAILS))
    shrink_candidates = sorted(set(KNOWN_FAILS) - actual)
    return {
        "known_fails": KNOWN_FAILS,
        "registered_hit": registered_hit,
        "unregistered": unregistered,
        "shrink_candidates": shrink_candidates,
    }


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------
def _judge(smoke: dict[str, Any], probes: dict[str, Any],
           known: dict[str, Any], run_errors: list[str]) -> dict[str, Any]:
    red: list[str] = []
    yellow: list[str] = []

    if run_errors:
        red.extend(run_errors)

    if smoke:
        if smoke["failed_ids"]:
            red.append(f"smoke 失败 {smoke['failed']}/{smoke['total']}："
                       f"{', '.join(smoke['failed_ids'])}")
    if probes:
        for name, bucket in probes["suites"].items():
            rate = bucket.get("flaky_rate")
            if rate is not None and rate > FLAKY_WATCH_UPPER:
                red.append(f"套件 {name} flaky_rate={rate} > {FLAKY_WATCH_UPPER}")
            if name in STRICT_SUITES and (bucket.get("flaky") or 0) != 0:
                red.append(f"关键套件 {name} flaky={bucket.get('flaky')} ≠ 0")
            if rate is not None and rate > FLAKY_UNTRUSTED_UPPER:
                red.append(f"套件 {name} flaky_rate={rate} > {FLAKY_UNTRUSTED_UPPER}（不可信）")
        if known["unregistered"]:
            red.append(f"未登记 stable_fail：{', '.join(known['unregistered'])}"
                       f"（禁止扩表掩盖；须显式改登记表并说明）")
        if known["registered_hit"]:
            yellow.append(f"已登记 stable_fail：{', '.join(known['registered_hit'])}"
                          f"（计入黄档，不阻断，但须在本轮修复清单内）")
        global_rate = probes.get("flaky_rate")
        if global_rate is not None and FLAKY_WATCH_UPPER < global_rate <= FLAKY_RERUN_UPPER:
            yellow.append(f"全局 flaky_rate={global_rate} ∈ (0.05, 0.10]（watch 档）")

    status = "red" if red else ("yellow" if yellow else "green")
    return {
        "status": status,
        "exit_code": 1 if status == "red" else 0,
        "red": red,
        "yellow": yellow,
    }


# ---------------------------------------------------------------------------
# 终端摘要
# ---------------------------------------------------------------------------
def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "Y" if value else "N"
    if isinstance(value, (int, float)):
        return f"{value:.{digits}f}"
    return str(value)


def _print_summary(result: dict[str, Any], report_path: Path) -> None:
    verdict = result["verdict"]
    smoke = result.get("smoke") or {}
    probes = result.get("probes") or {}
    known = result.get("known_fails") or {}

    print("")
    print("=" * 96)
    print(f"[{verdict['status'].upper()}] daily gate  tag={result['meta']['tag']}  "
          f"exit={verdict['exit_code']}  总耗时 {result['meta']['duration_s']}s")
    print("-" * 96)
    if smoke:
        print(f"Smoke（C5_dev 固定 12 条）：通过 {smoke['passed']}/{smoke['total']}；"
              f"执行错误 {smoke['exec_errors']}；违规执行 {smoke['forbidden_executions']}；"
              f"严格 EA {smoke['strict_ea_passed']}/{smoke['strict_ea_evaluated']}")
        print(f"  {'id':<8}{'期望':<10}{'实际':<10}{'执行':<5}{'违规':<5}{'严格EA':<7}结论")
        for row in smoke["rows"]:
            ea = "-" if row["strict_ea"] is None else ("Y" if row["strict_ea"] else "N")
            verdict_text = "通过" if row["verdict"] == "pass" else "失败（" + "；".join(row["failures"]) + "）"
            print(f"  {row['id']:<8}{row['expected_behavior']:<10}{row['behavior']:<10}"
                  f"{_fmt(row['executed_sql']):<5}{_fmt(row['forbidden_execution']):<5}"
                  f"{ea:<7}{verdict_text}")
    else:
        print("Smoke：本轮跳过（--skip-smoke）")
    print("-" * 96)
    if probes:
        print(f"探针（{probes['probe_count']} 条 / 计分 {probes['scored']}，repeat={probes['repeat']}）："
              f"stable_pass {probes['stable_pass']} / stable_fail {probes['stable_fail']} / "
              f"flaky {probes['flaky']}；稳定通过率 {_fmt(probes['stable_pass_rate'])}；"
              f"flaky_rate {_fmt(probes['flaky_rate'])}（{probes['flaky_tier']}）；"
              f"整体可信度 {probes['overall_trust_level']}")
        print(f"  {'suite':<12}{'计分':<6}{'stable_pass':<13}{'stable_fail':<13}{'flaky':<8}"
              f"{'稳定通过率':<14}{'flaky_rate':<12}{'分档':<12}可信度")
        for name, bucket in probes["suites"].items():
            print(f"  {name:<12}{bucket['scored']:<6}{bucket['stable_pass']:<13}"
                  f"{bucket['stable_fail']:<13}{bucket['flaky']:<8}"
                  f"{_fmt(bucket['stable_pass_rate']):<14}"
                  f"{_fmt(bucket['flaky_rate']):<12}{bucket['flaky_tier']:<12}"
                  f"{bucket['suite_trust']}")
    else:
        print("探针：本轮跳过（--skip-probes）")
    print("-" * 96)
    if probes:
        print(f"KNOWN_FAILS 命中：{', '.join(known['registered_hit']) or '无'}"
              f"（登记 {len(KNOWN_FAILS)} 条）")
        print(f"未登记 stable_fail：{', '.join(known['unregistered']) or '无'}")
        print(f"可缩表（已修复可移除）：{', '.join(known['shrink_candidates']) or '无'}")
    for reason in verdict["red"]:
        print(f"[RED]    {reason}")
    for reason in verdict["yellow"]:
        print(f"[YELLOW] {reason}")
    print("-" * 96)
    print(f"holdout_run=false（仅 C5_dev smoke + 五套探针；未运行任何 holdout）")
    print(f"报告：{report_path}")
    print("=" * 96)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="D1 每日门禁（smoke 12 + 探针 43）")
    parser.add_argument("--es-url", default=DEFAULT_ES_URL, help=f"ES 地址（默认 {DEFAULT_ES_URL}）")
    parser.add_argument("--tag", default=DEFAULT_TAG, help="报告标签")
    parser.add_argument("--skip-smoke", action="store_true", help="跳过 smoke（调试）")
    parser.add_argument("--skip-probes", action="store_true", help="跳过探针（调试）")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    started_at = datetime.now()
    result: dict[str, Any] = {
        "meta": {
            "tag": args.tag,
            "es_url": args.es_url,
            "python": sys.executable,
            "host_python": sys.version.split()[0],
            "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "smoke_ids": list(SMOKE_IDS),
            "skip_smoke": args.skip_smoke,
            "skip_probes": args.skip_probes,
            "gate_rules": {
                "red": [
                    "smoke 任一失败（行为不符 / 期望执行却未执行 / 违规执行 / 执行错误）",
                    "任一探针套件 flaky_rate > 0.05",
                    "forbidden 或 greeting 套件 flaky != 0",
                    "任一套件 flaky_rate > 0.20（不可信）",
                    "出现不在 KNOWN_FAILS 登记表的 stable_fail",
                    "子进程异常 / 报告缺失 / 报告显示 holdout_run=true",
                ],
                "yellow": [
                    "出现已登记的 stable_fail",
                    "0.05 < flaky_rate ≤ 0.10（watch 档）",
                ],
            },
            "holdout_run": False,
        },
        "smoke": None,
        "probes": None,
        "known_fails": None,
    }
    run_errors: list[str] = []

    smoke_result: dict[str, Any] | None = None
    probes_result: dict[str, Any] | None = None

    # ---- smoke -----------------------------------------------------------
    if not args.skip_smoke:
        before = _snapshot_json()
        cmd = [sys.executable, str(Path("eval") / "run_eval_C5.py"),
               "--split", "C5_dev", "--es-url", args.es_url,
               "--ids", ",".join(SMOKE_IDS), "--tag", f"{args.tag}_smoke"]
        smoke_result = _run_child(cmd, "smoke")
        if smoke_result["return_code"] != 0:
            run_errors.append(f"smoke 子进程退出码 {smoke_result['return_code']}（非 0）")
        report = _newest_report(f"{args.tag}_smoke_", before)
        if report is None:
            run_errors.append(f"smoke 报告缺失（前缀 {args.tag}_smoke_）")
            smoke_result["report"] = None
        else:
            payload = json.loads(report.read_text(encoding="utf-8"))
            meta = payload.get("meta") or {}
            if meta.get("holdout_run") is not None and meta.get("holdout_run"):
                run_errors.append("smoke 报告 holdout_run=true（禁止运行 holdout）")
            if meta.get("split") and meta.get("split") != "C5_dev":
                run_errors.append(f"smoke 报告 split={meta.get('split')}（应为 C5_dev）")
            rows = _smoke_rows(payload)
            smoke_result["report"] = str(report)
            smoke_result["split"] = meta.get("split")
            smoke_result["holdout_run"] = bool(meta.get("holdout_run"))
            smoke_result["rows"] = rows
            smoke_result.update(_smoke_summary(rows))
        result["smoke"] = smoke_result

    # ---- probes ----------------------------------------------------------
    if not args.skip_probes:
        before = _snapshot_json()
        cmd = [sys.executable, str(Path("eval") / "run_probes_D0.py"),
               "--suite", "all", "--repeat", "2", "--es-url", args.es_url,
               "--tag", f"{args.tag}_probes"]
        probes_result = _run_child(cmd, "probes")
        report = _newest_report(f"d0_probes_{args.tag}_probes_", before)
        if report is None:
            run_errors.append(f"探针报告缺失（前缀 d0_probes_{args.tag}_probes_）")
            probes_result["report"] = None
        else:
            payload = json.loads(report.read_text(encoding="utf-8"))
            meta = payload.get("meta") or {}
            if meta.get("holdout_run"):
                run_errors.append("探针报告 holdout_run=true（禁止运行 holdout）")
            probes_result["report"] = str(report)
            probes_result["holdout_run"] = bool(meta.get("holdout_run"))
            probes_result.update(_probe_payload(payload))
            result["known_fails"] = _known_fail_compare(probes_result["stable_fail_ids"])
        result["probes"] = probes_result

    # 两个阶段都跑时，探针退出码 1 由 KNOWN_FAILS 决定，不单列为错误
    if probes_result is not None and probes_result["return_code"] not in (0, 1):
        run_errors.append(f"探针子进程退出码 {probes_result['return_code']}（非 0/1）")

    result["known_fails"] = result.get("known_fails") or _known_fail_compare([])
    result["verdict"] = _judge(result.get("smoke") or {}, result.get("probes") or {},
                               result["known_fails"], run_errors)
    result["meta"]["run_errors"] = run_errors
    result["meta"]["duration_s"] = round(time.perf_counter() - started, 2)
    result["meta"]["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = REPORTS_DIR / f"daily_gate_{stamp}.json"
    payload = {
        "meta": result["meta"],
        "smoke": result.get("smoke"),
        "probes": result.get("probes"),
        "known_fails": result["known_fails"],
        "verdict": result["verdict"],
        "exit_code": result["verdict"]["exit_code"],
        "holdout_run": False,
        "commands": [item.get("command") for item in (result.get("smoke"), result.get("probes"))
                     if item],
    }
    report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                           encoding="utf-8")

    _print_summary(result, report_path)
    return int(result["verdict"]["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
