"""验证 Robot 硬件用例发现及精确选择。"""

import tempfile
import unittest
from pathlib import Path

from robot.running import TestSuiteBuilder

from libraries.execution.catalog import SelectTests, discover_tests
from libraries.execution.identity import dataset_id
from libraries.sntp.datasets import scenario_for_test


class CatalogTests(unittest.TestCase):
    def test_all_hardware_datasets_are_offered_without_smoke_or_opt_in_gates(
        self,
    ):
        """菜单须发现全部硬件ID，中文标题变化不能遗漏密集广播场景。"""
        entries = discover_tests()
        suite = TestSuiteBuilder().build(
            str(Path(__file__).resolve().parents[1] / "tests")
        )
        expected_ids = set()

        def collect_hardware(current_suite):
            expected_ids.update(
                dataset_id(test)
                for test in current_suite.tests
                if "hardware" in test.tags
            )
            for test in current_suite.tests:
                if "id:sntp.tc15.broadcastburst" in test.tags:
                    self.assertEqual(
                        scenario_for_test(test), ("TC-15", "broadcastBurst")
                    )
            for child in current_suite.suites:
                collect_hardware(child)

        collect_hardware(suite)
        self.assertEqual({entry.test_id for entry in entries}, expected_ids)
        self.assertTrue(
            any(
                entry.test_id == "sntp.tc15.broadcastburst"
                for entry in entries
            )
        )
        self.assertFalse(any("smoke" in entry.tags for entry in entries))

    def test_exact_selection_preserves_parent_setup_and_teardown(self):
        """重命名套件与条目后仍按稳定ID选择，并保留准备和收尾。"""
        entries = discover_tests()
        selected_entry = next(
            entry for entry in entries if entry.test_id == "sntp.tc14.source"
        )
        suite = TestSuiteBuilder().build(
            str(Path(__file__).resolve().parents[1] / "tests")
        )
        for group in suite.suites:
            group.name = "已修改协议标题"
            for child in group.suites:
                child.name = "已修改用例组标题"
                for test in child.tests:
                    test.name = "已修改数据集标题"
        suite.visit(SelectTests([selected_entry.test_id]))
        self.assertEqual(suite.test_count, 1)
        product_suite = suite.suites[0]
        self.assertEqual(product_suite.setup.name, "准备 SNTP 硬件套件")
        self.assertEqual(product_suite.teardown.name, "关闭 SNTP 硬件套件")
        with self.assertRaises(ValueError):
            SelectTests([])
        with self.assertRaises(ValueError):
            suite.visit(SelectTests(["unknown"]))

    def test_missing_or_duplicate_identifiers_are_rejected(self):
        """拒绝无法唯一选择的数据集，补充完整名称不再作为主键后的保护。"""
        for tags in ("hardware", "hardware    id:duplicate"):
            with (
                self.subTest(tags=tags),
                tempfile.TemporaryDirectory() as directory_name,
            ):
                source = Path(directory_name) / "cases.robot"
                source.write_text(
                    "*** Settings ***\nTest Tags    "
                    + tags
                    + "\n*** Test Cases ***\n甲\n    No Operation\n"
                    "乙\n    No Operation\n",
                    encoding="utf-8",
                )
                with self.assertRaisesRegex(ValueError, "id:"):
                    discover_tests(source)
