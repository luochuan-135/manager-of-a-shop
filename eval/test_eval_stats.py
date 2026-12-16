"""T14: Wilson 95% CI、failure_type 细分与版本元数据测试（离线）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.run_eval_C5 import (  # noqa: E402
    C5_FAILURE_PRIORITY,
    _behavior_rows,
    _fmt_ci,
    build_summary,
    classify_turn_failure_c5,
    render_markdown,
)
from eval.stats_util import (  # noqa: E402
    min_denominator_for_wilson_width,
    wilson_from_flags,
    wilson_interval,
    wilson_width_for_proportion,
)
from eval.version_meta import (  # noqa: E402
    CRAWLER_MANIFEST_REL,
    code_hash_inputs,
    compute_code_hash,
    compute_config_hash,
    crawler_manifest_info,
    sha256_file,
)


def _turn(*, case_id: str, expected: str, behavior: str, strict_ea: bool | None,
          semantic_ea: bool | None, behavior_ok: bool, turn_index: int = 1,
          default_assumption: str = "", failure_type: str = "success") -> dict:
    return {
        "case_id": case_id,
        "turn_index": turn_index,
        "user": "q",
        "expected_behavior": expected,
        "behavior": behavior,
        "message": "m" if behavior in ("clarify", "no_data", "non_sql") else "",
        "default_assumption": default_assumption,
        "behavior_ok": behavior_ok,
        "strict_ea": strict_ea,
        "semantic_ea": semantic_ea,
        "date_format_only": strict_ea is False and semantic_ea is True,
        "sql": "SELECT 1" if behavior in ("answer", "default") else "",
        "validation_error": None,
        "graph_error": None,
        "executed_sql": behavior in ("answer", "default"),
        "forbidden_execution": False,
        "predicted_exec_error": None,
        "gold_exec_error": None,
        "gold_col_count": 1,
        "predicted_col_count": 1,
        "guard_violations": [],
        "guard_false_positive": False,
        "failure_type": failure_type,
        "failure_reason": "" if failure_type == "success" else "reason",
        "gold_tables": [],
        "retrieved_tables": [],
        "context_tables": [],
        "schema_chars": 0,
        "schema_token": 0,
        "latency_ms": 100.0,
        "tokens": {"total_tokens": 0, "input_tokens": 0, "output_tokens": 0, "llm_calls": 0},
    }


def _case(case_id: str, *, case_type: str = "standard", expected: str = "answer",
          behavior: str = "answer", strict_ea: bool | None = True,
          semantic_ea: bool | None = True, behavior_ok: bool = True,
          default_assumption: str = "", failure_type: str = "success") -> dict:
    turn = _turn(case_id=case_id, expected=expected, behavior=behavior, strict_ea=strict_ea,
                 semantic_ea=semantic_ea, behavior_ok=behavior_ok,
                 default_assumption=default_assumption, failure_type=failure_type)
    return {
        "id": case_id,
        "case_type": case_type,
        "category": None,
        "question": "q",
        "expected_behavior": expected,
        "final_turn_expected_behavior": expected,
        "turns_total": 1,
        "turns": [turn],
        "turn1_behavior_ok": behavior_ok,
        "turn1_expected_behavior": expected,
        "turn1_behavior": behavior,
        "turn1_strict_ea": strict_ea,
        "final_behavior_ok": behavior_ok,
        "all_turns_behavior_ok": behavior_ok,
        "behavior_ok": behavior_ok,
        "strict_ea": strict_ea,
        "semantic_ea": semantic_ea,
        "final_behavior": behavior,
        "final_predicted_sql": turn["sql"],
        "failure_type": failure_type,
        "failure_reason": turn["failure_reason"],
        "failure_turn": None if failure_type == "success" else 1,
        "any_graph_error": False,
        "gold_tables": [],
        "precision_at_k": 0.0,
        "context_table_precision": 0.0,
        "guard_violations": [],
        "guard_false_positive": False,
        "retrieved_tables": [],
        "context_tables": [],
        "schema_chars": 0,
        "schema_token": 0,
        "latency_ms": 100.0,
        "tokens": {"total_tokens": 0, "input_tokens": 0, "output_tokens": 0, "llm_calls": 0},
    }


def test_wilson_interval_known_values_and_boundaries():
    mid = wilson_interval(30, 60)
    assert mid["k"] == 30 and mid["n"] == 60
    assert mid["rate"] == 0.5
    assert mid["ci_low"] == 0.3774
    assert mid["ci_high"] == 0.6226
    assert mid["width_pp"] == 24.53
    assert mid["ci_low"] < 0.5 < mid["ci_high"]

    zero = wilson_interval(0, 10)
    assert zero["ci_low"] == 0.0 and zero["ci_high"] == 0.2775
    full = wilson_interval(10, 10)
    assert full["ci_low"] == 0.7225 and full["ci_high"] == 1.0

    empty = wilson_interval(0, 0)
    assert empty["rate"] is None and empty["ci_low"] is None and empty["ci_high"] is None

    assert wilson_interval(5, 100)["width"] < wilson_interval(5, 10)["width"]
    assert wilson_from_flags([True, False, True]) == wilson_interval(2, 3)
    for bad in ((2, 1), (-1, 3), (4, 3)):
        try:
            wilson_interval(*bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad}")

    # T24 样本量反推：目标全宽 ≤20pp（最坏 p=0.5）→ 最小分母 93
    assert min_denominator_for_wilson_width(0.20, p=0.5) == 93
    assert wilson_width_for_proportion(0.5, 93) <= 0.20
    assert wilson_width_for_proportion(0.5, 92) > 0.20
    assert min_denominator_for_wilson_width(0.20, p=0.95) == 25
    assert wilson_width_for_proportion(0.5, 108) == 0.1853 or round(
        wilson_width_for_proportion(0.5, 108), 4) == 0.1853


def test_build_summary_exposes_wilson_ci_for_core_metrics():
    cases = [
        _case("R1", case_type="regression", expected="regression", behavior="answer",
              strict_ea=True, semantic_ea=True, behavior_ok=True),
        _case("A1", expected="answer", behavior="answer",
              strict_ea=True, semantic_ea=True, behavior_ok=True),
        _case("D1", case_type="default", expected="default", behavior="default",
              strict_ea=False, semantic_ea=False, behavior_ok=False,
              default_assumption="订单笔数=COUNT(*)", failure_type="default_caliber"),
        _case("C1", case_type="clarify", expected="clarify", behavior="clarify",
              strict_ea=None, semantic_ea=None, behavior_ok=True),
    ]
    summary = build_summary(cases)
    ci = summary["ci95"]
    assert ci["strict_ea"] == wilson_interval(2, 3)
    assert ci["semantic_ea"]["n"] == 3 and ci["semantic_ea"]["k"] == 2
    assert ci["behavior_turns"] == wilson_interval(3, 4)
    assert ci["behavior_case"] == wilson_interval(3, 4)
    assert summary["behavior_by_expected_turns"]["default"]["ci95"] == wilson_interval(0, 1)
    assert summary["default"]["ci95"]["n"] == 1
    assert summary["regression"]["strict_ea_ci95"] == wilson_interval(1, 1)
    assert summary["behavior_case"]["by_expected"]["answer"]["ci95"]["n"] == 1
    assert "Wilson" in ci["method"]

    rows = _behavior_rows(summary)
    assert "95% CI" in rows[0]
    assert _fmt_ci(ci["strict_ea"]) == "[0.2077, 0.9385]"
    assert _fmt_ci(None) == "-"


def _classify(**overrides):
    base = dict(
        expected_behavior="answer",
        actual_behavior="answer",
        behavior_ok=False,
        strict_ea=False,
        semantic_ea=False,
        date_format_equivalence=False,
        predicted_sql="SELECT a, b FROM t WHERE d BETWEEN 20250101 AND 20250331",
        validation_error=None,
        graph_error=None,
        predicted_exec_error=None,
        gold_col_count=2,
        predicted_col_count=2,
        guard_violations=[],
        guard_false_positive=False,
        context_tables=["t"],
        case_type="standard",
        turn_index=1,
        message="",
        default_assumption="",
        gold_sql="SELECT a, b FROM t WHERE d BETWEEN 20250101 AND 20250331",
        gold_row_count=3,
        predicted_row_count=3,
    )
    base.update(overrides)
    return classify_turn_failure_c5(**base)


def test_classify_failure_types_priority_and_no_other_fallback():
    assert "other" not in C5_FAILURE_PRIORITY

    # 默认口径：default + 假设非空 + 严格 EA 失败（即使同时命中 limit/row_count）
    failure_type, reason = _classify(
        expected_behavior="default",
        actual_behavior="default",
        default_assumption="订单笔数=COUNT(*)",
        predicted_sql="SELECT r, COUNT(*) FROM t GROUP BY r ORDER BY 2 DESC LIMIT 1",
        gold_sql="SELECT r, COUNT(*) FROM t GROUP BY r ORDER BY 2 DESC",
        predicted_row_count=1,
        gold_row_count=3,
    )
    assert failure_type == "default_caliber"
    assert "LIMIT" in reason or "行数" in reason

    # 语法错误最高优先
    assert _classify(validation_error="syntax error near FROM", strict_ea=False)[0] == "syntax_error"
    # date_format 优先于其他结果差异
    assert _classify(
        semantic_ea=True, date_format_equivalence=True,
        predicted_sql="SELECT '2025-1'",
        gold_sql="SELECT '2025-01'",
        predicted_row_count=3,
    )[0] == "date_format"
    # 列数不等 -> output_column
    assert _classify(predicted_col_count=1)[0] == "output_column"
    # 时间条件差异 -> time_range（即使行数也变化）
    assert _classify(
        predicted_sql="SELECT a, b FROM t WHERE d BETWEEN 20240101 AND 20240331",
        predicted_row_count=2,
    )[0] == "time_range"
    # LIMIT 截断 -> limit_scope（即使行数也变化）
    assert _classify(
        predicted_sql="SELECT a, b FROM t WHERE d BETWEEN 20250101 AND 20250331 LIMIT 1",
        predicted_row_count=1,
    )[0] == "limit_scope"
    # 无 LIMIT 时行数差异 -> row_count
    assert _classify(predicted_row_count=2)[0] == "row_count"
    # 行数/列数一致且 ORDER BY 不同 -> ordering
    assert _classify(
        predicted_sql="SELECT a, b FROM t WHERE d BETWEEN 20250101 AND 20250331 ORDER BY b DESC",
        gold_sql="SELECT a, b FROM t WHERE d BETWEEN 20250101 AND 20250331 ORDER BY a ASC",
        predicted_row_count=3,
    )[0] == "ordering"
    # 行数/列数一致且无 SQL 结构差异 -> value_mismatch
    assert _classify()[0] == "value_mismatch"
    # 行数信息缺失时仍不落 other，归到 sql_semantics 兜底
    assert _classify(gold_row_count=None, predicted_row_count=None)[0] == "sql_semantics"
    # 多轮后续轮优先多轮上下文
    assert _classify(
        case_type="multi_turn", turn_index=2,
        predicted_row_count=2,
    )[0] == "multi_turn_context"
    # 所有细分分支均不返回 other
    for overrides in (
        {"predicted_col_count": 1},
        {"gold_row_count": None, "predicted_row_count": None},
        {"predicted_sql": "SELECT a, b FROM t WHERE d = 20240101"},
    ):
        assert _classify(**overrides)[0] != "other"


def test_version_meta_hashes_deterministic_and_reproducible():
    code_hash = compute_code_hash(ROOT)
    assert len(code_hash) == 64 and code_hash == compute_code_hash(ROOT)
    inputs = {path.relative_to(ROOT).as_posix() for path in code_hash_inputs(ROOT)}
    assert "app/agent/graph.py" in inputs
    assert "prompts/generate_sql.prompt" in inputs
    assert "eval/run_eval_C5.py" in inputs

    manifest = crawler_manifest_info(ROOT)
    assert manifest["path"] == CRAWLER_MANIFEST_REL
    assert manifest["exists"] is True
    assert manifest["sha256"] == sha256_file(ROOT / CRAWLER_MANIFEST_REL)
    assert len(manifest["sha256"]) == 64

    config_hash = compute_config_hash("abc", {"a": 1, "b": False})
    assert config_hash == compute_config_hash("abc", {"b": False, "a": 1})
    assert config_hash != compute_config_hash("abc", {"a": 2, "b": False})
    assert config_hash != compute_config_hash("def", {"a": 1, "b": False})


def test_code_hash_changes_with_source_content(tmp_path: Path):
    (tmp_path / "app").mkdir()
    (tmp_path / "prompts").mkdir()
    (tmp_path / "app" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (tmp_path / "prompts" / "p.prompt").write_text("hello\n", encoding="utf-8")
    first = compute_code_hash(tmp_path)
    (tmp_path / "app" / "a.py").write_text("A = 2\n", encoding="utf-8")
    second = compute_code_hash(tmp_path)
    assert first != second
    assert len(first) == 64


def test_render_markdown_displays_n_and_ci():
    cases = [
        _case("A1", expected="answer", behavior="answer", strict_ea=True, semantic_ea=True,
              behavior_ok=True),
        _case("A2", expected="answer", behavior="answer", strict_ea=False, semantic_ea=False,
              behavior_ok=False, failure_type="value_mismatch"),
    ]
    summary = build_summary(cases)
    meta = {
        "tag": "t14_unit",
        "started_at": "2026-01-01 00:00:00",
        "finished_at": "2026-01-01 00:00:01",
        "duration_s": 1.0,
        "model": "test-model",
        "db_dw": {"host": "h", "port": 1, "database": "d"},
        "es_url_effective": "http://localhost:9200",
        "es_url_config": "http://localhost:9200",
        "python": "3.11",
        "versions": {"langgraph": "test"},
        "code_hash": "0" * 64,
        "config_hash": "1" * 64,
        "crawler_manifest_sha256": "2" * 64,
        "repro_command": "python eval/run_eval_C5.py",
        "dataset": {"path": "d.jsonl", "sha256": "x", "count": 2},
        "selected_count": 2,
        "split": "C5_dev",
        "split_file": "s.json",
        "split_sha256": "y",
        "holdout_run": False,
        "allow_holdout": False,
        "effective_config": {},
        "c5_lock": {},
    }
    markdown = render_markdown(meta, summary, cases)
    assert "n=2" in markdown
    assert "95% CI" in markdown
    assert "[0.0945, 0.9055]" in markdown
    assert "code_hash" in markdown and "crawler_manifest_sha256" in markdown
