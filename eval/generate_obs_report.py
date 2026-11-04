#!/usr/bin/env python
"""D3-1 三层可观测性聚合（只读报告/日志，产出日报；不参与门禁判定）。

数据来源（全部真实落点，缺失即显式标注）：
- 基础设施：``eval/reports/D2R2L_*.json``（meta.duration_s / smoke.duration_s /
  probes.duration_s / 冒烟逐题 latency_ms）、``eval/reports/schedule/daily_gate_*.log``
  （环境就绪、Docker 引擎就绪、滚动窗口 healthy）。
- LLM：门禁报告中 ``smoke.report`` 指向的 C5 runner 报告 ``summary.tokens``。
- Agent 行为：门禁报告 ``smoke``/``probes`` 段、探针报告 ``summary``、
  ``logs/app*.log`` 中的 observability 结构化 JSON 行（output_guard_blocked 等）。
- 体积：C/D/E 磁盘占用、Docker VHDX、portability bundle、TEI 模型权重（只读文件系统/文件大小）。

用法：
  .venv/Scripts/python.exe eval/generate_obs_report.py
  .venv/Scripts/python.exe eval/generate_obs_report.py --days 7 --out eval/reports/OBSERVABILITY_DAILY.md
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

GATE_TAG_PREFIX = "D2R2L"
LEDGER_NAME = "D2R2L_DAYS.json"
DEFAULT_THRESHOLDS = {
    "p99_ms_max": 5000.0,
    "exec_error_rate_max": 0.0,
    "flaky_rate_max": 0.05,
    "forbidden_max": 0,
    "tokens_per_query_max": 2000.0,
    "price_per_million_tokens": 1.0,
}

_STRUCT_RE = re.compile(r"app\.agent\.observability:emit:\d+ - (\{.*\})\s*$")
_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_ENV_READY_RE = re.compile(r"环境就绪（耗时 (\d+)s")
_DOCKER_READY_RE = re.compile(r"Docker 引擎就绪（耗时 (\d+)s")
_HEALTHY_RE = re.compile(r"滚动窗口：.*healthy=(true|false)")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="三层可观测性日报聚合（D3-1）")
    p.add_argument("--reports-dir", default="eval/reports")
    p.add_argument("--logs-dir", default="logs")
    p.add_argument("--out", default="eval/reports/OBSERVABILITY_DAILY.md")
    p.add_argument("--json-out", default="eval/reports/OBSERVABILITY_DAILY.json")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--thresholds", default="eval/obs_thresholds.yaml")
    return p.parse_args()


def load_thresholds(path: Path) -> tuple[dict, str]:
    """优先 PyYAML，不可用则手写解析 ``key: value``；始终回退默认值。"""
    data = dict(DEFAULT_THRESHOLDS)
    origin = "默认值"
    if not path.exists():
        return data, f"{origin}（阈值文件缺失：{path}）"
    text = path.read_text(encoding="utf-8")
    parsed: dict = {}
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(text) or {}
        if isinstance(loaded, dict):
            parsed = {str(k): v for k, v in loaded.items()}
            origin = "PyYAML"
    except Exception:  # noqa: BLE001
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, value = line.split(":", 1)
            raw = value.strip()
            try:
                parsed[key.strip()] = float(raw) if "." in raw else int(raw)
            except ValueError:
                parsed[key.strip()] = raw
        origin = "手写解析"
    for key, default in DEFAULT_THRESHOLDS.items():
        if key in parsed and parsed[key] is not None:
            try:
                data[key] = float(parsed[key]) if isinstance(default, float) else int(parsed[key])
            except (TypeError, ValueError):
                pass
    return data, f"{origin}（{path}）"


def percentile(values: list[float], p: float) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return float(vals[0])
    k = (len(vals) - 1) * (p / 100.0)
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return float(vals[int(k)])
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def num(value, digits: int = 2, suffix: str = "") -> str:
    if value is None:
        return "无数据"
    return f"{value:.{digits}f}{suffix}"


def pct(value) -> str:
    return "无数据" if value is None else f"{value * 100:.2f}%"


def _gb(value) -> float:
    return round(float(value) / (1024 ** 3), 2)


def collect_disk_stats() -> dict:
    """只读采集磁盘/VHDX/bundle/模型体积；不调用 Docker，不改变任何状态。"""
    repo_root = Path(__file__).resolve().parents[1]
    drives: dict = {}
    for name in ("C", "D", "E"):
        try:
            usage = shutil.disk_usage(f"{name}:\\")
            drives[name] = {
                "total_gb": _gb(usage.total),
                "used_gb": _gb(usage.used),
                "free_gb": _gb(usage.free),
            }
        except Exception as exc:  # noqa: BLE001
            drives[name] = {"error": type(exc).__name__}

    candidates: list[Path] = []
    settings = Path(os.path.expanduser("~")) / "AppData" / "Roaming" / "Docker" / "settings-store.json"
    try:
        if settings.is_file():
            payload = json.loads(settings.read_text(encoding="utf-8"))
            custom = payload.get("CustomWslDistroDir")
            if custom:
                candidates.append(Path(custom) / "disk" / "docker_data.vhdx")
    except Exception:  # noqa: BLE001
        pass
    candidates.extend([
        Path(os.path.expanduser("~")) / "AppData" / "Local" / "Docker" / "wsl" / "disk" / "docker_data.vhdx",
        Path("D:/DockerData/DockerDesktopWSL/disk/docker_data.vhdx"),
    ])
    vhdx = None
    for candidate in candidates:
        try:
            if candidate.is_file():
                vhdx = {"path": str(candidate), "size_gb": _gb(candidate.stat().st_size)}
                break
        except Exception:  # noqa: BLE001
            continue

    bundle = repo_root / "deploy" / "dist" / "portability_bundle.zip"
    bundle_info = {"path": str(bundle), "size_gb": _gb(bundle.stat().st_size)} if bundle.is_file() else None

    model_info = None
    for base in [repo_root] + list(repo_root.parents):
        candidate = base / "2_ziliao" / "docker" / "embedding" / "bge-large-zh-v1.5"
        if candidate.is_dir():
            total = sum(f.stat().st_size for f in candidate.rglob("*") if f.is_file())
            model_info = {"path": str(candidate), "size_gb": _gb(total)}
            break

    return {
        "drives": drives,
        "docker_vhdx": vhdx,
        "portability_bundle": bundle_info,
        "model_weights": model_info,
    }


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def run_date(meta: dict, fallback_path: Path) -> str | None:
    started = str(meta.get("started_at") or "")
    m = _DATE_RE.match(started)
    if m:
        return m.group(1)
    m = _DATE_RE.search(fallback_path.name)
    return m.group(1) if m else None


# --------------------------------------------------------------------------- #
# 门禁报告与台账
# --------------------------------------------------------------------------- #
def discover_gate_reports(reports_dir: Path) -> list[dict]:
    """发现 D2R2L 门禁报告；同一 tag+started_at 的副本去重（daily_gate_*.json）。"""
    seen: set[tuple[str, str]] = set()
    runs: list[dict] = []
    for path in sorted(reports_dir.glob("*.json")):
        data = load_json(path)
        if not isinstance(data, dict):
            continue
        meta, smoke, probes = data.get("meta"), data.get("smoke"), data.get("probes")
        if not isinstance(meta, dict) or not isinstance(smoke, dict) or not isinstance(probes, dict):
            continue
        tag = str(meta.get("tag") or "")
        if not tag.startswith(GATE_TAG_PREFIX + "_"):
            continue
        key = (tag, str(meta.get("started_at")))
        if key in seen:
            continue
        seen.add(key)
        runs.append({
            "path": str(path),
            "tag": tag,
            "date": run_date(meta, path),
            "meta": meta,
            "smoke": smoke,
            "probes": probes,
            "verdict": (data.get("verdict") or {}).get("status"),
            "holdout_run": bool(data.get("holdout_run") or meta.get("holdout_run")),
        })
    runs.sort(key=lambda r: (r["date"] or "", str(r["meta"].get("started_at"))))
    return runs


def load_ledger(reports_dir: Path) -> tuple[dict[str, dict], str]:
    path = reports_dir / LEDGER_NAME
    if not path.exists():
        return {}, f"台账缺失（{path}）"
    data = load_json(path)
    ledger: dict[str, dict] = {}
    for item in (data or {}).get("days", []) if isinstance(data, dict) else []:
        tag = str(item.get("tag") or "")
        if tag:
            ledger[tag] = item
    return ledger, str(path)


def resolve_report_link(link, reports_dir: Path) -> Path | None:
    if not link:
        return None
    path = Path(str(link))
    if path.exists():
        return path
    alt = reports_dir / path.name
    return alt if alt.exists() else None


def load_case_latencies(smoke_doc: dict | None) -> list[float]:
    """逐题延迟：优先 case.latency_ms，缺失时退回 turns[*].latency_ms（不重复计）。"""
    if not isinstance(smoke_doc, dict):
        return []
    out: list[float] = []
    for case in smoke_doc.get("cases") or []:
        value = case.get("latency_ms")
        if isinstance(value, (int, float)):
            out.append(float(value))
            continue
        turns = case.get("turns")
        if isinstance(turns, list):
            for turn in turns:
                value = (turn or {}).get("latency_ms")
                if isinstance(value, (int, float)):
                    out.append(float(value))
    return out


# --------------------------------------------------------------------------- #
# 基础设施：调度日志
# --------------------------------------------------------------------------- #
def scan_schedule_logs(schedule_dir: Path, start: str, end: str) -> dict:
    result = {
        "files": [],
        "env_ready_s": [],
        "docker_ready_s": [],
        "rolling": None,
        "missing": [],
    }
    if not schedule_dir.exists():
        result["missing"].append(f"调度日志目录不存在（{schedule_dir}）")
        return result
    for path in sorted(schedule_dir.glob("daily_gate_*.log")):
        m = re.search(r"daily_gate_(\d{8})", path.name)
        if not m:
            continue
        file_date = f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:8]}"
        if not (start <= file_date <= end):
            continue
        result["files"].append(str(path))
        env_c, docker_c, healthy_c = 0, 0, 0
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    m = _ENV_READY_RE.search(line)
                    if m:
                        result["env_ready_s"].append(float(m.group(1)))
                        env_c += 1
                    m = _DOCKER_READY_RE.search(line)
                    if m:
                        result["docker_ready_s"].append(float(m.group(1)))
                        docker_c += 1
                    m = _HEALTHY_RE.search(line)
                    if m:
                        healthy_c += 1
                        result["rolling"] = {
                            "date": file_date,
                            "healthy": m.group(1) == "true",
                            "line": line.strip()[:220],
                        }
        except OSError as exc:  # pragma: no cover
            result["missing"].append(f"读取失败 {path}: {exc}")
            continue
        if env_c == 0:
            result["missing"].append(f"{path.name} 未匹配到『环境就绪（耗时）』行（旧格式或日志被截断）")
        if docker_c == 0:
            result["missing"].append(f"{path.name} 未匹配到『Docker 引擎就绪（耗时）』行")
        if healthy_c == 0:
            result["missing"].append(f"{path.name} 未匹配到『滚动窗口…healthy=』行")
    return result


# --------------------------------------------------------------------------- #
# Agent 行为：结构化日志
# --------------------------------------------------------------------------- #
def scan_structured_logs(logs_dir: Path, start: str, end: str) -> dict:
    result = {
        "files": [],
        "lines_scanned": 0,
        "structured": 0,
        "events": {},
        "guard_blocked": 0,
        "error_code_nonnull": 0,
        "date_min": None,
        "date_max": None,
        "missing": [],
    }
    if not logs_dir.exists():
        result["missing"].append(f"日志目录不存在（{logs_dir}）")
        return result
    files = sorted(logs_dir.glob("app*.log"))
    if not files:
        result["missing"].append(f"{logs_dir} 下无 app*.log")
        return result
    events: dict[str, int] = defaultdict(int)
    for path in files:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    m = _DATE_RE.match(line)
                    if m and not (start <= m.group(1) <= end):
                        continue
                    result["lines_scanned"] += 1
                    sm = _STRUCT_RE.search(line)
                    if not sm:
                        continue
                    try:
                        payload = json.loads(sm.group(1))
                    except json.JSONDecodeError:
                        continue
                    result["structured"] += 1
                    day = str(payload.get("ts") or "")
                    if len(day) >= 10:
                        d = day[:10]
                        if result["date_min"] is None or d < result["date_min"]:
                            result["date_min"] = d
                        if result["date_max"] is None or d > result["date_max"]:
                            result["date_max"] = d
                    events[str(payload.get("event"))] += 1
                    if payload.get("output_guard_blocked") is True:
                        result["guard_blocked"] += 1
                    code = payload.get("error_code")
                    if code not in (None, "", "none"):
                        result["error_code_nonnull"] += 1
        except OSError as exc:  # pragma: no cover
            result["missing"].append(f"读取失败 {path}: {exc}")
            continue
        result["files"].append(str(path))
    result["events"] = dict(sorted(events.items(), key=lambda kv: -kv[1]))
    if result["structured"] == 0:
        result["missing"].append("日志中未找到 observability 结构化 JSON 行")
    return result


# --------------------------------------------------------------------------- #
# 聚合
# --------------------------------------------------------------------------- #
def aggregate(args: argparse.Namespace) -> dict:
    reports_dir = Path(args.reports_dir)
    logs_dir = Path(args.logs_dir)
    schedule_dir = reports_dir / "schedule"
    thresholds, thresholds_source = load_thresholds(Path(args.thresholds))

    runs = discover_gate_reports(reports_dir)
    ledger, ledger_source = load_ledger(reports_dir)

    all_dates = [r["date"] for r in runs if r["date"]]
    end = max(all_dates) if all_dates else datetime.now().strftime("%Y-%m-%d")
    end_dt = datetime.strptime(end, "%Y-%m-%d")
    start = (end_dt - timedelta(days=max(args.days, 1) - 1)).strftime("%Y-%m-%d")

    window_runs = [r for r in runs if r["date"] and start <= r["date"] <= end]
    missing: list[dict] = []
    for r in window_runs:
        led = ledger.get(r["tag"]) or {}
        r["invalidated"] = bool(led.get("invalidated"))
        r["invalidated_reason"] = led.get("invalidated_reason")
        r["scheduled_date"] = led.get("scheduled_date")
        linked_smoke = resolve_report_link((r["smoke"] or {}).get("report"), reports_dir)
        linked_probes = resolve_report_link((r["probes"] or {}).get("report"), reports_dir)
        smoke_doc = load_json(linked_smoke) if linked_smoke else None
        r["smoke_summary"] = (smoke_doc or {}).get("summary") if smoke_doc else None
        r["smoke_doc"] = smoke_doc
        r["probes_summary"] = (load_json(linked_probes) or {}).get("summary") if linked_probes else None
        if not linked_smoke:
            missing.append({"layer": "LLM/基础设施", "dimension": "冒烟延迟与 token",
                            "reason": f"{r['tag']} 的 smoke.report 路径无法解析"})
        if not linked_probes:
            missing.append({"layer": "Agent 行为", "dimension": "探针 summary",
                            "reason": f"{r['tag']} 的 probes.report 路径无法解析"})

    valid_runs = [r for r in window_runs if not r.get("invalidated")]

    # 基础设施：耗时与延迟
    gate_durations = [r["meta"].get("duration_s") for r in valid_runs]
    smoke_durations = [(r["smoke"] or {}).get("duration_s") for r in valid_runs]
    probe_durations = [(r["probes"] or {}).get("duration_s") for r in valid_runs]
    latencies: list[float] = []
    for r in valid_runs:
        latencies.extend(load_case_latencies(r.get("smoke_doc")))

    exec_errors = sum(int((r["smoke"] or {}).get("exec_errors") or 0) for r in valid_runs)
    executed = sum(int((r["smoke"] or {}).get("executed") or 0) for r in valid_runs)
    exec_error_rate = (exec_errors / executed) if executed else None
    forbidden = sum(int((r["smoke"] or {}).get("forbidden_executions") or 0) for r in valid_runs)

    throughput: dict[str, list[str]] = defaultdict(list)
    for r in window_runs:
        label = r["tag"] + ("（作废）" if r.get("invalidated") else "")
        throughput[r["date"]].append(label)

    schedule = scan_schedule_logs(schedule_dir, start, end)
    structured = scan_structured_logs(logs_dir, start, end)

    # LLM：token / 成本
    input_tokens = 0
    output_tokens = 0
    total_tokens = 0
    query_count = 0
    token_runs = 0
    for r in valid_runs:
        summary = r["smoke_summary"] or {}
        tok = summary.get("tokens") or {}
        cases = summary.get("cases") or []
        if not tok:
            continue
        token_runs += 1
        input_tokens += int(tok.get("input_total") or 0)
        output_tokens += int(tok.get("output_total") or 0)
        total_tokens += int(tok.get("total_total") or 0)
        query_count += int(summary.get("total") or len(cases) or 0)
    tokens_per_query = (total_tokens / query_count) if query_count else None
    price = float(thresholds["price_per_million_tokens"])
    cost_total = (total_tokens / 1_000_000.0) * price if tokens_per_query is not None else None
    cost_per_query = (cost_total / query_count) if (cost_total is not None and query_count) else None
    if token_runs == 0:
        missing.append({"layer": "LLM", "dimension": "token 入/出与成本",
                        "reason": "窗口内有效运行的 runner 报告均无 summary.tokens"})

    # Agent 行为
    smoke_passed = sum(int((r["smoke"] or {}).get("passed") or 0) for r in valid_runs)
    smoke_total = sum(int((r["smoke"] or {}).get("total") or 0) for r in valid_runs)
    smoke_pass_rate = (smoke_passed / smoke_total) if smoke_total else None
    latest = valid_runs[-1] if valid_runs else None

    probe_stable = sum(int((r["probes"] or {}).get("stable_pass") or 0) for r in valid_runs)
    probe_fail = sum(int((r["probes"] or {}).get("stable_fail") or 0) for r in valid_runs)
    probe_flaky = sum(int((r["probes"] or {}).get("flaky") or 0) for r in valid_runs)
    flaky_rates = [float((r["probes"] or {}).get("flaky_rate") or 0.0) for r in valid_runs]
    flaky_rate_max = max(flaky_rates) if flaky_rates else None
    scored = sum(int((r["probes"] or {}).get("scored") or 0) for r in valid_runs)

    answer_empty = 0
    default_empty = 0
    probe_field_runs = 0
    for r in valid_runs:
        summary = r["probes_summary"] or {}
        if "answer_empty_sql_ids" in summary:
            probe_field_runs += 1
        if isinstance(summary.get("answer_empty_sql_ids"), list):
            answer_empty += len(summary["answer_empty_sql_ids"])
        if isinstance(summary.get("default_empty_sql_ids"), list):
            default_empty += len(summary["default_empty_sql_ids"])
    if probe_field_runs == 0:
        missing.append({"layer": "Agent 行为", "dimension": "answer_empty_sql / default_empty_sql",
                        "reason": "探针报告 summary 无对应字段"})

    # 阈值判定
    p99_ms = percentile(latencies, 99)
    checks = [
        {"layer": "基础设施", "metric": "冒烟单题延迟 P99（ms）", "value": p99_ms,
         "threshold": thresholds["p99_ms_max"], "unit": "ms", "op": ">"},
        {"layer": "基础设施", "metric": "执行错误率", "value": exec_error_rate,
         "threshold": thresholds["exec_error_rate_max"], "unit": "", "op": ">"},
        {"layer": "Agent 行为", "metric": "探针 flaky_rate（窗口最大）", "value": flaky_rate_max,
         "threshold": thresholds["flaky_rate_max"], "unit": "", "op": ">"},
        {"layer": "Agent 行为", "metric": "forbidden_executions 合计", "value": forbidden,
         "threshold": thresholds["forbidden_max"], "unit": "", "op": ">"},
        {"layer": "LLM", "metric": "Token/query", "value": tokens_per_query,
         "threshold": thresholds["tokens_per_query_max"], "unit": "token", "op": ">"},
    ]
    alerts = [
        c for c in checks
        if c["value"] is not None and float(c["value"]) > float(c["threshold"])
    ]

    infra_missing = list(schedule["missing"]) + list(structured["missing"]) + [
        "该维度无结构化数据" if structured["structured"] == 0 else ""
    ]
    infra_missing = [m for m in infra_missing if m]

    missing_all = list(missing)
    missing_all += [{"layer": "基础设施", "dimension": "调度日志行", "reason": m} for m in infra_missing]
    missing_all += [{"layer": "LLM", "dimension": "token/成本", "reason": m} for m in
                    ([] if token_runs else ["窗口内有效运行无 token 数据"])]
    missing_all += [{"layer": "Agent 行为", "dimension": "answer_empty_sql/default_empty_sql",
                     "reason": "探针 summary 无对应字段"} if not probe_field_runs else {}]
    missing_all = [m for m in missing_all if m]

    runs_json = []
    for r in window_runs:
        smoke = r["smoke"] or {}
        probes = r["probes"] or {}
        summ = r["smoke_summary"] or {}
        lat = summ.get("latency_ms") or {}
        tok = summ.get("tokens") or {}
        runs_json.append({
            "date": r["date"],
            "tag": r["tag"],
            "report": r["path"],
            "invalidated": bool(r.get("invalidated")),
            "invalidated_reason": r.get("invalidated_reason"),
            "verdict": r["verdict"],
            "gate_duration_s": r["meta"].get("duration_s"),
            "smoke_duration_s": smoke.get("duration_s"),
            "probes_duration_s": probes.get("duration_s"),
            "smoke_passed": smoke.get("passed"),
            "smoke_total": smoke.get("total"),
            "exec_errors": smoke.get("exec_errors"),
            "executed": smoke.get("executed"),
            "forbidden_executions": smoke.get("forbidden_executions"),
            "latency_p50_ms": lat.get("p50"),
            "latency_p95_ms": lat.get("p95"),
            "latency_p99_ms": lat.get("p99"),
            "tokens_total": tok.get("total_total"),
            "tokens_per_query": tok.get("token_per_query"),
            "probe_stable_pass": probes.get("stable_pass"),
            "probe_stable_fail": probes.get("stable_fail"),
            "probe_flaky": probes.get("flaky"),
            "probe_flaky_rate": probes.get("flaky_rate"),
        })

    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "window": {"days": args.days, "start": start, "end": end, "tag_prefix": GATE_TAG_PREFIX},
        "thresholds": thresholds,
        "thresholds_source": thresholds_source,
        "ledger_source": ledger_source,
        "sources": {
            "infrastructure": {
                "gate_reports": [r["path"] for r in valid_runs],
                "schedule_logs": schedule["files"],
                "note": "门禁耗时/冒烟耗时/探针耗时来自报告 meta 与子任务段；就绪耗时来自调度文本日志",
            },
            "llm": {
                "reports": [r["path"] for r in valid_runs if r.get("smoke_summary")],
                "fields": "runner summary.tokens（input_total/output_total/total_total/token_per_query）",
            },
            "agent_behavior": {
                "gate_reports": [r["path"] for r in valid_runs],
                "structured_logs": structured["files"],
                "fields": "smoke passed/total、probes stability、forbidden_executions、output_guard_blocked",
            },
        },
        "missing": missing_all,
        "infrastructure": {
            "gate_duration_p50_s": percentile(gate_durations, 50),
            "gate_duration_p95_s": percentile(gate_durations, 95),
            "gate_duration_p99_s": percentile(gate_durations, 99),
            "smoke_duration_p50_s": percentile(smoke_durations, 50),
            "smoke_duration_p95_s": percentile(smoke_durations, 95),
            "smoke_duration_p99_s": percentile(smoke_durations, 99),
            "probes_duration_p50_s": percentile(probe_durations, 50),
            "probes_duration_p95_s": percentile(probe_durations, 95),
            "probes_duration_p99_s": percentile(probe_durations, 99),
            "latency_p50_ms": percentile(latencies, 50),
            "latency_p95_ms": percentile(latencies, 95),
            "latency_p99_ms": percentile(latencies, 99),
            "latency_sample_count": len(latencies),
            "exec_errors": exec_errors,
            "executed_turns": executed,
            "exec_error_rate": exec_error_rate,
            "gate_runs_total": len(window_runs),
            "gate_runs_valid": len(valid_runs),
            "gate_runs_invalidated": len(window_runs) - len(valid_runs),
            "throughput_by_day": {k: v for k, v in sorted(throughput.items())},
            "env_ready_s_p50": percentile(schedule["env_ready_s"], 50),
            "env_ready_s_max": max(schedule["env_ready_s"]) if schedule["env_ready_s"] else None,
            "docker_ready_s_p50": percentile(schedule["docker_ready_s"], 50),
            "docker_ready_s_max": max(schedule["docker_ready_s"]) if schedule["docker_ready_s"] else None,
            "rolling_window": schedule["rolling"],
            "missing": infra_missing,
        },
        "llm": {
            "input_tokens_total": input_tokens if token_runs else None,
            "output_tokens_total": output_tokens if token_runs else None,
            "total_tokens_total": total_tokens if token_runs else None,
            "query_count": query_count if token_runs else None,
            "tokens_per_query": tokens_per_query,
            "runs_with_tokens": token_runs,
            "price_per_million_tokens": price,
            "cost_total_yuan": cost_total,
            "cost_per_query_yuan": cost_per_query,
            "assumption": "输入/输出按统一单价计费、未计缓存命中与检索/推理服务成本；token 为报告统计口径（非供应商账单）",
            "missing": [] if token_runs else ["窗口内有效运行无 token 数据（报告 summary.tokens 缺失）"],
        },
        "agent_behavior": {
            "smoke_passed": smoke_passed,
            "smoke_total": smoke_total,
            "smoke_pass_rate": smoke_pass_rate,
            "latest_run": None if not latest else {
                "tag": latest["tag"], "date": latest["date"],
                "passed": (latest["smoke"] or {}).get("passed"),
                "total": (latest["smoke"] or {}).get("total"),
                "strict_ea": (latest["smoke"] or {}).get("strict_ea_passed"),
                "strict_ea_evaluated": (latest["smoke"] or {}).get("strict_ea_evaluated"),
            },
            "probe_stable_pass": probe_stable,
            "probe_stable_fail": probe_fail,
            "probe_flaky": probe_flaky,
            "probe_scored": scored,
            "flaky_rate_max": flaky_rate_max,
            "forbidden_executions": forbidden,
            "output_guard_blocked": structured["guard_blocked"] if structured["structured"] else None,
            "structured_log_events": structured["events"],
            "structured_log_lines": structured["structured"],
            "structured_log_date_range": [structured["date_min"], structured["date_max"]],
            "error_code_nonnull": structured["error_code_nonnull"] if structured["structured"] else None,
            "answer_empty_sql": answer_empty if probe_field_runs else None,
            "default_empty_sql": default_empty if probe_field_runs else None,
            "missing": [] if (structured["structured"] and probe_field_runs) else
                       [m for m in structured["missing"] if "结构化" in m] +
                       ([] if probe_field_runs else ["answer_empty_sql/default_empty_sql：探针 summary 无字段"]),
        },
        "runs": runs_json,
        "alerts": alerts,
        "checks": checks,
        "disk": collect_disk_stats(),
    }


# --------------------------------------------------------------------------- #
# Markdown 渲染
# --------------------------------------------------------------------------- #
def render_md(report: dict) -> str:
    infra = report["infrastructure"]
    llm = report["llm"]
    agent = report["agent_behavior"]
    th = report["thresholds"]
    win = report["window"]

    status = lambda hit: "⚠️" if hit else "OK"  # noqa: E731
    hit_p99 = infra["latency_p99_ms"] is not None and infra["latency_p99_ms"] > th["p99_ms_max"]
    hit_exec = infra["exec_error_rate"] is not None and infra["exec_error_rate"] > th["exec_error_rate_max"]
    hit_flaky = agent["flaky_rate_max"] is not None and agent["flaky_rate_max"] > th["flaky_rate_max"]
    hit_forbidden = agent["forbidden_executions"] is not None and agent["forbidden_executions"] > th["forbidden_max"]
    hit_tokens = llm["tokens_per_query"] is not None and llm["tokens_per_query"] > th["tokens_per_query_max"]

    lines: list[str] = []
    add = lines.append
    add(f"# 可观测性日报（三层聚合）")
    add("")
    add(f"- 生成时间：{report['generated_at']}")
    add(f"- 统计窗口：{win['start']} ~ {win['end']}（最近 {win['days']} 天，窗口终点取报告最新日期）")
    add(f"- 门禁运行：{infra['gate_runs_total']} 次（有效 {infra['gate_runs_valid']}，"
        f"台账作废 {infra['gate_runs_invalidated']}；门槛口径 D2R2L 前缀，与同名副本已去重）")
    add(f"- 阈值文件：{report['thresholds_source']}")
    add(f"- 台账：{report['ledger_source']}")
    add("")
    add("## 三层总览")
    add("")
    add("| 层 | 状态 | 关键指标 | 数据来源 |")
    add("| --- | --- | --- | --- |")
    add(f"| 基础设施 | {'⚠️' if (hit_p99 or hit_exec) else 'OK'} | 门禁 P95 {num(infra['gate_duration_p95_s'],1,'s')}；"
        f"冒烟 P99 延迟 {num(infra['latency_p99_ms'],0,'ms')}；执行错误率 {pct(infra['exec_error_rate'])} | 门禁 JSON + schedule 日志 |")
    add(f"| LLM | {'⚠️' if hit_tokens else 'OK'} | Token/query {num(llm['tokens_per_query'],1)}；"
        f"估算成本 ¥{num(llm['cost_total_yuan'],4)} | runner 报告 summary.tokens |")
    add(f"| Agent 行为 | {'⚠️' if (hit_flaky or hit_forbidden) else 'OK'} | 冒烟通过率 {pct(agent['smoke_pass_rate'])}；"
        f"flaky {agent['probe_flaky']}；forbidden {agent['forbidden_executions']} | 门禁 JSON + 探针报告 + 结构化日志 |")
    add("")

    add("## 一、基础设施层")
    add("")
    add("| 指标 | 值 | 阈值 | 状态 | 说明 |")
    add("| --- | --- | --- | --- | --- |")
    add(f"| 门禁总耗时 P50/P95/P99 | {num(infra['gate_duration_p50_s'],1,'s')} / "
        f"{num(infra['gate_duration_p95_s'],1,'s')} / {num(infra['gate_duration_p99_s'],1,'s')} | — | — | meta.duration_s（有效运行） |")
    add(f"| 冒烟子进程耗时 P50/P95/P99 | {num(infra['smoke_duration_p50_s'],1,'s')} / "
        f"{num(infra['smoke_duration_p95_s'],1,'s')} / {num(infra['smoke_duration_p99_s'],1,'s')} | — | — | smoke.duration_s |")
    add(f"| 探针子进程耗时 P50/P95/P99 | {num(infra['probes_duration_p50_s'],1,'s')} / "
        f"{num(infra['probes_duration_p95_s'],1,'s')} / {num(infra['probes_duration_p99_s'],1,'s')} | — | — | probes.duration_s |")
    add(f"| 冒烟单题延迟 P50/P95/P99 | {num(infra['latency_p50_ms'],0,'ms')} / "
        f"{num(infra['latency_p95_ms'],0,'ms')} / {num(infra['latency_p99_ms'],0,'ms')} | "
        f"P99 ≤ {num(th['p99_ms_max'],0,'ms')} | {status(hit_p99)} | 逐题 latency_ms 池化（n={infra['latency_sample_count']}） |")
    add(f"| 执行错误率 | {pct(infra['exec_error_rate'])}（{infra['exec_errors']}/{infra['executed_turns']} 次执行） | "
        f"≤ {pct(th['exec_error_rate_max'])} | {status(hit_exec)} | smoke.exec_errors / smoke.executed |")
    add(f"| 每日吞吐（门禁次数） | {infra['gate_runs_total']} 次 / {len(infra['throughput_by_day'])} 天 | — | — | 见逐次明细 |")
    add(f"| 环境就绪耗时 P50/最大 | {num(infra['env_ready_s_p50'],0,'s')} / {num(infra['env_ready_s_max'],0,'s')} | — | — | schedule 日志『环境就绪』 |")
    add(f"| Docker 引擎就绪耗时 P50/最大 | {num(infra['docker_ready_s_p50'],0,'s')} / {num(infra['docker_ready_s_max'],0,'s')} | — | — | schedule 日志『Docker 引擎就绪』 |")
    rolling = infra.get("rolling_window")
    if rolling:
        add(f"| 滚动窗口健康 | healthy={str(rolling['healthy']).lower()}（{rolling['date']}） | — | — | {rolling['line']} |")
    else:
        add("| 滚动窗口健康 | 无数据 | — | — | schedule 日志未匹配 healthy= 行 |")
    add("")
    add(f"数据来源：门禁报告 {len(report['sources']['infrastructure']['gate_reports'])} 个（meta/smoke/probes 段）、"
        f"调度日志 {len(report['sources']['infrastructure']['schedule_logs'])} 个。")
    add("")
    missing_infra = infra["missing"]
    add("缺失说明：" + ("；".join(missing_infra) if missing_infra else "无（各维度均有实测值）"))
    add("")

    add("## 二、LLM 层")
    add("")
    add("| 指标 | 值 | 阈值 | 状态 | 说明 |")
    add("| --- | --- | --- | --- | --- |")
    add(f"| 输入 token 合计 | {num(llm['input_tokens_total'],0)} | — | — | summary.tokens.input_total |")
    add(f"| 输出 token 合计 | {num(llm['output_tokens_total'],0)} | — | — | summary.tokens.output_total |")
    add(f"| Token/query | {num(llm['tokens_per_query'],1)} | ≤ {num(th['tokens_per_query_max'],0)} | {status(hit_tokens)} | 池化 total/{llm['query_count'] or '无数据'} 题 |")
    add(f"| 估算成本（合计） | ¥{num(llm['cost_total_yuan'],4)} | — | — | 单价 ¥{num(llm['price_per_million_tokens'],2)}/1M token |")
    add(f"| 估算成本（每题） | ¥{num(llm['cost_per_query_yuan'],6)} | — | — | 同上 |")
    add("")
    add(f"数据来源：{llm['runs_with_tokens']} 份 C5 runner 报告 summary.tokens（经门禁报告 smoke.report 链接解析）。")
    add("")
    add(f"缺失说明：{'无' if llm['runs_with_tokens'] else '窗口内有效运行无 token 数据'}"
        f"；成本为估算——{llm['assumption']}。")
    add("")

    add("## 三、Agent 行为层")
    add("")
    add("| 指标 | 值 | 阈值 | 状态 | 说明 |")
    add("| --- | --- | --- | --- | --- |")
    add(f"| 冒烟通过率 | {pct(agent['smoke_pass_rate'])}（{agent['smoke_passed']}/{agent['smoke_total']}） | — | — | 有效运行池化 |")
    latest = agent.get("latest_run") or {}
    if latest:
        add(f"| 最近一次冒烟 | {latest['passed']}/{latest['total']}（{latest['tag']}） | — | — | strict EA "
            f"{latest['strict_ea']}/{latest['strict_ea_evaluated']} |")
    add(f"| 探针 stable_pass / stable_fail | {agent['probe_stable_pass']} / {agent['probe_stable_fail']} | — | — | 计分 {agent['probe_scored']} |")
    add(f"| 探针 flaky | {agent['probe_flaky']} | flaky_rate ≤ {num(th['flaky_rate_max'],2)} | {status(hit_flaky)} | "
        f"窗口最大 flaky_rate {num(agent['flaky_rate_max'],3)} |")
    add(f"| forbidden_executions 合计 | {agent['forbidden_executions']} | ≤ {num(th['forbidden_max'],0)} | {status(hit_forbidden)} | smoke.forbidden_executions |")
    add(f"| output_guard_blocked | {num(agent['output_guard_blocked'],0)} | — | — | 结构化日志 output_guard_blocked=true |")
    add(f"| answer_empty_sql | {num(agent['answer_empty_sql'],0)} | — | — | 探针 summary.answer_empty_sql_ids |")
    add(f"| default_empty_sql | {num(agent['default_empty_sql'],0)} | — | — | 探针 summary.default_empty_sql_ids |")
    add("")
    add(f"数据来源：门禁报告 smoke/probes 段 + 探针报告 summary + 结构化日志 "
        f"{len(report['sources']['agent_behavior']['structured_logs'])} 个文件"
        f"（{agent['structured_log_lines']} 条 emit，"
        f"覆盖 {agent['structured_log_date_range'][0]} ~ {agent['structured_log_date_range'][1]}，"
        f"事件 {', '.join(list(agent['structured_log_events'])[:6]) or '无'}）。")
    add("")
    missing_agent = agent["missing"]
    add("缺失说明：" + ("；".join(missing_agent) if missing_agent else "无（各维度均有实测值）"))
    add("")

    add("## 四、体积与磁盘")
    add("")
    disk = report.get("disk") or {}
    add("| 项 | 值 |")
    add("| --- | --- |")
    for name, info in (disk.get("drives") or {}).items():
        if "free_gb" in info:
            add(f"| {name} 盘 | 已用 {info['used_gb']} GB / 总 {info['total_gb']} GB；**剩余 {info['free_gb']} GB** |")
        else:
            add(f"| {name} 盘 | 采集失败（{info.get('error', 'unknown')}） |")
    vhdx = disk.get("docker_vhdx")
    if vhdx:
        add(f"| Docker VHDX | `{vhdx['path']}`（{vhdx['size_gb']} GB） |")
    else:
        add("| Docker VHDX | 未找到 |")
    bundle = disk.get("portability_bundle")
    if bundle:
        add(f"| Portability bundle | `{bundle['path']}`（{bundle['size_gb']} GB） |")
    else:
        add("| Portability bundle | 未生成 |")
    model = disk.get("model_weights")
    if model:
        add(f"| TEI 模型权重 | `{model['path']}`（{model['size_gb']} GB） |")
    else:
        add("| TEI 模型权重 | 未找到 |")
    add("")
    add("> 体积数据为只读采集（磁盘/文件大小），不调用 Docker，不影响门禁。")
    add("")

    add("## 逐次门禁明细")
    add("")
    add("| 日期 | tag | 门禁耗时 | 冒烟耗时 | 探针耗时 | 冒烟通过 | 执行错误 | forbidden | P99 延迟 | flaky_rate | 台账 |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for r in report["runs"]:
        tag = r["tag"] + (" ⚠️作废" if r["invalidated"] else "")
        led = "invalidated:" + str(r.get("invalidated_reason")) if r["invalidated"] else "valid"
        add(f"| {r['date']} | {tag} | {num(r['gate_duration_s'],1,'s')} | {num(r['smoke_duration_s'],1,'s')} | "
            f"{num(r['probes_duration_s'],1,'s')} | {num(r['smoke_passed'],0)}/{num(r['smoke_total'],0)} | "
            f"{num(r['exec_errors'],0)} | {num(r['forbidden_executions'],0)} | "
            f"{num(r['latency_p99_ms'],0,'ms')} | {num(r['probe_flaky_rate'],3)} | {led} |")
    add("")
    add("每日吞吐：")
    add("")
    for day, tags in infra["throughput_by_day"].items():
        add(f"- {day}：{len(tags)} 次（{'、'.join(tags)}）")
    add("")

    add("## 告警清单")
    add("")
    if not report["alerts"]:
        add("- 无（所有受检指标均在阈值内）")
    else:
        for a in report["alerts"]:
            unit = a["unit"]
            add(f"- **⚠️ {a['layer']}｜{a['metric']}**：实测 {a['value']:.4g}{unit} > 阈值 {a['threshold']}{unit}")
    add("")
    add("> 口径说明：本报告仅聚合已有报告/日志，不参与门禁判定，不改动台账；台账标记为 invalidated 的"
        "运行（环境未就绪/自测）不计入聚合，仅列入逐次明细。")
    add("")
    return "\n".join(lines)


def main() -> int:
    args = parse_args()
    report = aggregate(args)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_md(report), encoding="utf-8")
    json_out = Path(args.json_out)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[obs] 窗口 {report['window']['start']} ~ {report['window']['end']}，"
          f"有效门禁 {report['infrastructure']['gate_runs_valid']}/{report['infrastructure']['gate_runs_total']}")
    print(f"[obs] Markdown: {out}")
    print(f"[obs] JSON: {json_out}")
    print(f"[obs] 告警 {len(report['alerts'])} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
