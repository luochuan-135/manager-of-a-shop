"""Schema 渲染器（app/agent/schema_renderer.py）单元测试。

纯 Python，无 LLM、无数据库、无题号硬编码：
    .venv\\Scripts\\python.exe eval\\test_schema_renderer.py
    .venv\\Scripts\\python.exe -m unittest eval.test_schema_renderer -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agent.schema_renderer import render_schema  # noqa: E402
from eval.metrics_util import count_tokens  # noqa: E402


def _column(name: str, role: str = "dimension", examples: int = 5) -> dict:
    return {
        "name": name,
        "type": "varchar(30)",
        "role": role,
        "description": f"{name} 的中文描述",
        "alias": [f"{name}别名"],
        "examples": [f"{name}_example_{index}" for index in range(examples)],
    }


def _table_infos(examples: int = 5) -> list[dict]:
    return [
        {
            "name": "fact_order",
            "role": "fact",
            "description": "订单事实表，记录每一笔订单的金额、数量与归属维度",
            "columns": [
                _column("order_id", "primary_key", examples),
                _column("customer_id", "foreign_key", examples),
                _column("order_amount", "measure", examples),
            ],
        },
        {
            "name": "dim_customer",
            "role": "dim",
            "description": "客户维度表，记录客户姓名、等级与所在城市",
            "columns": [
                _column("customer_name", examples=examples),
                _column("member_level", examples=examples),
            ],
        },
        {
            "name": "dim_product",
            "role": "dim",
            "description": "商品维度表，记录商品名称、品类与品牌",
            "columns": [
                _column("product_name", examples=examples),
                _column("category", examples=examples),
                _column("brand", examples=examples),
            ],
        },
    ]


class SchemaRendererTest(unittest.TestCase):
    def test_verbose_same_as_str_when_max_examples_not_reached(self):
        table_infos = _table_infos()
        self.assertEqual(render_schema(table_infos, mode="verbose", max_examples=50), str(table_infos))

    def test_verbose_default_mode_matches_str(self):
        table_infos = _table_infos()
        self.assertEqual(render_schema(table_infos), str(table_infos))

    def test_verbose_empty_list_matches_str(self):
        self.assertEqual(render_schema([], mode="verbose", max_examples=50), str([]))

    def test_verbose_truncates_examples_without_dropping_tables_or_columns(self):
        table_infos = _table_infos(examples=60)
        rendered = render_schema(table_infos, mode="verbose", max_examples=3)
        self.assertLess(count_tokens(rendered), count_tokens(render_schema(table_infos, mode="verbose",
                                                                          max_examples=50)))
        for table_info in table_infos:
            self.assertIn(table_info["name"], rendered)
            for column in table_info["columns"]:
                self.assertIn(column["name"], rendered)
        # 逐列抽样确认示例被裁剪到 3 个，且前 3 个原样保留
        self.assertIn("order_id_example_0", rendered)
        self.assertIn("order_id_example_2", rendered)
        self.assertNotIn("order_id_example_3", rendered)

    def test_compact_keeps_all_names_and_is_smaller(self):
        table_infos = _table_infos(examples=60)
        rendered = render_schema(table_infos, mode="compact", max_examples=3)
        verbose = render_schema(table_infos, mode="verbose", max_examples=50)
        for table_info in table_infos:
            self.assertIn(table_info["name"], rendered)
            self.assertIn(table_info["role"], rendered)
            self.assertIn(table_info["description"], rendered)
            for column in table_info["columns"]:
                self.assertIn(column["name"], rendered)
                self.assertIn(column["description"], rendered)
                self.assertIn(column["alias"][0], rendered)
                self.assertIn(column["examples"][2], rendered)
                self.assertNotIn(column["examples"][3], rendered)
        self.assertLess(count_tokens(rendered), count_tokens(verbose))

    def test_compact_does_not_leak_dict_keys(self):
        rendered = render_schema(_table_infos(), mode="compact", max_examples=3)
        for key in ("'name':", "'type':", "'role':", "'columns':", "'examples':"):
            self.assertNotIn(key, rendered)

    def test_render_does_not_mutate_input(self):
        table_infos = _table_infos()
        before = str(table_infos)
        render_schema(table_infos, mode="compact", max_examples=1)
        render_schema(table_infos, mode="verbose", max_examples=1)
        self.assertEqual(str(table_infos), before)

    def test_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            render_schema(_table_infos(), mode="pretty")


if __name__ == "__main__":
    unittest.main(verbosity=2)
