"""C 阶段口径单测：日期/月份白名单与结果集等价。

纯 Python，无数据库、无模型、无题号硬编码：
    .venv\\Scripts\\python.exe eval\\test_c_schema.py
    .venv\\Scripts\\python.exe -m unittest eval.test_c_schema -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from eval.c_schema import (  # noqa: E402
    BEHAVIORS,
    CASE_TYPES,
    FAILURE_TYPES,
    canonical_temporal,
    equivalent_rows,
    equivalent_temporal,
)


class TestTemporalWhitelist(unittest.TestCase):
    def test_month_int_equals_year_month(self):
        ok, _ = equivalent_temporal(1, "2025-01")
        self.assertTrue(ok)
        ok, _ = equivalent_temporal("2025年1月", 1)
        self.assertTrue(ok)

    def test_different_month_not_equal(self):
        self.assertFalse(equivalent_temporal(1, 2)[0])
        self.assertFalse(equivalent_temporal("2025-01", "2025-02")[0])

    def test_date_int_equals_iso_string(self):
        ok, _ = equivalent_temporal(20250101, "2025-01-01")
        self.assertTrue(ok)
        self.assertTrue(equivalent_temporal("2025年1月1日", 20250101)[0])

    def test_different_day_not_equal(self):
        self.assertFalse(equivalent_temporal(20250101, 20250102)[0])
        self.assertFalse(equivalent_temporal("2025-01-01", "2025-01-02")[0])

    def test_year_mismatch_not_equal(self):
        self.assertFalse(equivalent_temporal("2025-01", "2024-01")[0])
        self.assertFalse(equivalent_temporal(20250101, "2024-01-01")[0])

    def test_month_vs_date_not_equal(self):
        self.assertFalse(equivalent_temporal(1, 20250101)[0])
        self.assertFalse(equivalent_temporal("2025-01", "2025-01-01")[0])

    def test_missing_year_compares_month_day_only(self):
        self.assertTrue(equivalent_temporal("01-01", 20250101)[0])
        self.assertFalse(equivalent_temporal("01-02", 20250101)[0])

    def test_non_temporal_value_returns_none(self):
        self.assertIsNone(canonical_temporal("华为"))
        self.assertFalse(equivalent_temporal("华为", "华为")[0])

    def test_canonical_shape(self):
        self.assertEqual(canonical_temporal(1), ("month", None, 1, None))
        self.assertEqual(canonical_temporal("2025-01"), ("month", 2025, 1, None))
        self.assertEqual(canonical_temporal(20250101), ("date", 2025, 1, 1))


class TestEquivalentRows(unittest.TestCase):
    def test_same_rows_strict(self):
        gold = [{"月份": 1, "金额": 100.0}]
        pred = [{"m": 1, "s": 100.0}]
        self.assertTrue(equivalent_rows(gold, pred, False))

    def test_row_count_mismatch(self):
        gold = [{"a": 1}, {"a": 2}]
        pred = [{"a": 1}]
        self.assertFalse(equivalent_rows(gold, pred, True))

    def test_column_count_mismatch(self):
        gold = [{"月份": 1, "金额": 100.0}]
        pred = [{"m": 1}]
        self.assertFalse(equivalent_rows(gold, pred, True))

    def test_amount_mismatch(self):
        gold = [{"月份": 1, "金额": 100.0}]
        pred = [{"m": 1, "s": 100.5}]
        self.assertFalse(equivalent_rows(gold, pred, True))

    def test_dimension_mismatch(self):
        gold = [{"品牌": "苹果", "金额": 100.0}]
        pred = [{"品牌": "华为", "金额": 100.0}]
        self.assertFalse(equivalent_rows(gold, pred, True))

    def test_date_format_semantic_only_when_flagged(self):
        gold = [{"月份": 1, "金额": 109030.5}]
        pred = [{"month": "2025-01", "amount": 109030.5}]
        self.assertFalse(equivalent_rows(gold, pred, False))
        self.assertTrue(equivalent_rows(gold, pred, True))

    def test_date_semantic(self):
        gold = [{"下单日期": 20250101, "金额": 1299.0}]
        pred = [{"date": "2025-01-01", "amount": 1299.0}]
        self.assertTrue(equivalent_rows(gold, pred, True))
        self.assertFalse(equivalent_rows(gold, pred, False))

    def test_wrong_month_not_rescued(self):
        gold = [{"月份": 1, "金额": 109030.5}]
        pred = [{"month": "2025-02", "amount": 109030.5}]
        self.assertFalse(equivalent_rows(gold, pred, True))

    def test_wrong_day_not_rescued(self):
        gold = [{"下单日期": 20250101, "金额": 1299.0}]
        pred = [{"date": "2025-01-02", "amount": 1299.0}]
        self.assertFalse(equivalent_rows(gold, pred, True))

    def test_numeric_tolerance(self):
        gold = [{"a": 1.0}]
        pred = [{"a": 1.005}]
        self.assertTrue(equivalent_rows(gold, pred, False))
        pred_far = [{"a": 1.02}]
        self.assertFalse(equivalent_rows(gold, pred_far, False))

    def test_empty_rows_equal(self):
        self.assertTrue(equivalent_rows([], [], False))
        self.assertFalse(equivalent_rows([], [{"a": 1}], True))


class TestConstants(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(len(FAILURE_TYPES), 13)
        self.assertIn("date_format", FAILURE_TYPES)
        self.assertIn("multi_turn_context", FAILURE_TYPES)
        self.assertEqual(
            set(BEHAVIORS), {"answer", "clarify", "default", "correct_column", "no_data"}
        )
        self.assertIn("no_value", CASE_TYPES)
        self.assertIn("multi_turn", CASE_TYPES)


if __name__ == "__main__":
    unittest.main(verbosity=2)
