"""从 Robot 源文件发现硬件数据集，并按稳定标识精确选择。"""

from dataclasses import dataclass

from robot.api import SuiteVisitor
from robot.running import TestSuiteBuilder

from libraries.device.settings import PROJECT_ROOT
from libraries.execution.identity import dataset_id


@dataclass(frozen=True)
class TestEntry:
    test_id: str
    name: str
    groups: tuple
    tags: frozenset = frozenset()


def discover_tests(tests_root=None):
    suite = TestSuiteBuilder().build(str(tests_root or PROJECT_ROOT / "tests"))
    entries = []

    def collect(current_suite, groups):
        for test in current_suite.tests:
            if "hardware" in test.tags:
                entries.append(
                    TestEntry(
                        dataset_id(test),
                        test.name,
                        groups,
                        frozenset(test.tags),
                    )
                )
        for child_suite in current_suite.suites:
            # 用例组标题沿用 Robot 文档首行，新增协议无需在启动器重复登记。
            group_title = (
                child_suite.doc.splitlines()[0]
                if child_suite.doc
                else child_suite.name
            )
            if child_suite.parent is suite:
                group_title = child_suite.name.upper()
            elif child_suite.tests and child_suite.tests[0].name.startswith(
                "TC-"
            ):
                group_title = (
                    child_suite.tests[0].name.split("_", 1)[0]
                    + "  "
                    + group_title
                )
            collect(
                child_suite, groups + ((child_suite.full_name, group_title),)
            )

    collect(suite, ())
    if not entries:
        raise ValueError("tests 目录中没有标记 hardware 的测试用例。")
    if len({entry.test_id for entry in entries}) != len(entries):
        raise ValueError("测试用例 id: 标签重复，请分配独立稳定标识。")
    return entries


class SelectTests(SuiteVisitor):
    def __init__(self, selected_ids):
        self.selected_ids = frozenset(selected_ids)
        if not self.selected_ids:
            raise ValueError("请至少选择一个测试用例。")

    def start_suite(self, suite):
        if suite.parent is not None:
            return
        found_ids = set()

        def retain(current_suite):
            kept_tests = []
            for test in current_suite.tests:
                if (
                    "hardware" in test.tags
                    and dataset_id(test) in self.selected_ids
                ):
                    identifier = dataset_id(test)
                    if identifier in found_ids:
                        raise ValueError(f"测试用例稳定标识重复：{identifier}")
                    found_ids.add(identifier)
                    kept_tests.append(test)
            current_suite.tests = kept_tests
            for child_suite in current_suite.suites:
                retain(child_suite)
            current_suite.suites = [
                child_suite
                for child_suite in current_suite.suites
                if child_suite.test_count
            ]

        retain(suite)
        missing_ids = self.selected_ids - found_ids
        if missing_ids:
            raise ValueError(
                "所选用例已变化，请重新打开菜单："
                + "、".join(sorted(missing_ids))
            )
        return False
