"""保护伪同步、内部错误误报和套件收尾后统计失真；均不连接设备。"""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

from robot.api import ExecutionResult

from libraries.errors import (
    EnvironmentSetupError,
    StopRequestedError,
    TesterError,
    WaitTimeoutError,
)
from libraries.execution.catalog import discover_tests
from libraries.execution.runner import run_selected
from libraries.execution.specialties import Specialty, prepare_run
from libraries.sntp.evidence import EvidenceRecorder
from libraries.sntp.library import SntpLibrary
from libraries.sntp.scenarios import ScenarioRig
from unit_tests.test_sntp_review_regressions import CalibrationFixture


class LifecycleFixture(CalibrationFixture):
    def deliver(self, count, *args, **kwargs):
        original_fault = self.fault
        if self.fault == "ignoreFollowup" and self.ever_synced:
            self.fault = "ignoreCalibration"
        try:
            return super().deliver(count, *args, **kwargs)
        finally:
            self.fault = original_fault


class LifecycleTests(unittest.TestCase):
    def test_synced_status_cannot_hide_missing_calibration_or_followup(self):
        """循环中停止校时、最终忽略小偏移均须失败，状态一直显示sync。"""
        for mode in ("unicast", "broadcast"):
            for fault in (None, "ignoreCalibration", "ignoreFollowup"):
                with self.subTest(mode=mode, fault=fault):
                    fixture = LifecycleFixture(self, mode, fault)
                    if fault:
                        with self.assertRaises(AssertionError):
                            fixture.rig.run_scenario("TC-15", mode)
                    else:
                        fixture.rig.run_scenario("TC-15", mode)
                        events = [
                            json.loads(line)
                            for line in (
                                fixture.rig.recorder.output_root / "sntp.jsonl"
                            )
                            .read_text(encoding="utf-8")
                            .splitlines()
                        ]
                        calibrations = [
                            event
                            for event in events
                            if event["kind"] == "lifecycleCalibration"
                        ]
                        self.assertEqual(len(calibrations), 31)
                        self.assertTrue(
                            all(event["passed"] for event in calibrations)
                        )
                        self.assertEqual(fixture.rig.samples.call_count, 32)

    def test_old_sync_without_new_packets_cannot_pass_first_cycle(self):
        """使用真实样本等待逻辑，旧同步状态和历史报文不能替代本轮刺激。"""
        fixture = LifecycleFixture(self)
        fixture.rig.samples = ScenarioRig.samples.__get__(fixture.rig)
        with self.assertRaises(WaitTimeoutError):
            fixture.rig.run_scenario("TC-15", "broadcast")


class ErrorClassificationTests(unittest.TestCase):
    def test_background_source_code_errors_are_distinct_from_socket_failures(
        self,
    ):
        """后台回调类型错误属于测试器，套接字失败属于环境。"""
        for cause, error_type in (
            (TypeError("后台代码错误"), TesterError),
            (OSError("套接字失败"), EnvironmentSetupError),
        ):
            with (
                self.subTest(cause=type(cause).__name__),
                tempfile.TemporaryDirectory() as name,
            ):
                rig = ScenarioRig({}, name)
                rig.source = Mock()
                failure = RuntimeError("时间源后台失败")
                failure.__cause__ = cause
                rig.source.raise_if_failed.side_effect = failure
                with self.assertRaises(error_type):
                    rig.check_source()
                rig.source = Mock()
                rig.auxiliary_sources = [Mock(), Mock()]
                rig.auxiliary_sources[-1].raise_if_failed.side_effect = failure
                with self.assertRaises(error_type) as raised:
                    rig.wait(lambda remaining: True, 1, "后台故障传播")
                self.assertIs(raised.exception.__cause__, failure)

    def test_internal_errors_stop_after_restoration_and_keep_traceback(self):
        """脚本类型错误不能记为设备故障，同时保证恢复仍实际被调用。"""
        errors = [
            (TypeError("内部类型错误"), "testerFailure", TesterError),
            (
                AssertionError("设备行为不符"),
                "functionalFailure",
                AssertionError,
            ),
            (TimeoutError("设备响应超时"), "functionalFailure", TimeoutError),
            (
                EnvironmentSetupError("串口断开"),
                "environmentFailure",
                EnvironmentSetupError,
            ),
            (StopRequestedError("停止"), "cancelled", StopRequestedError),
        ]
        for error, outcome, raised_type in errors:
            with (
                self.subTest(outcome=outcome),
                tempfile.TemporaryDirectory() as name,
            ):
                library = SntpLibrary()
                library.rig = Mock()
                library.rig.recorder = EvidenceRecorder(name)
                library.rig.restore.return_value = []
                library.rig.run_scenario.side_effect = error
                library.variable = Mock(
                    side_effect=lambda name, default=None: default
                )
                with self.assertRaises(raised_type) as raised:
                    library.run_scenario("TC-02", "0")
                library.rig.restore.assert_called_once()
                result = library.results[-1]
                self.assertEqual(result["test_outcome"], outcome)
                if outcome == "testerFailure":
                    self.assertIn("TypeError", result["traceback"])
                    self.assertIs(raised.exception.__cause__, error)
                    self.assertTrue(raised.exception.ROBOT_EXIT_ON_FAILURE)


class FinalResultTests(unittest.TestCase):
    def test_suite_teardown_failure_reconciles_counts_and_final_test_status(
        self,
    ):
        """真实运行 Robot，父套件与叶套件收尾失败都必须修正最终统计。"""
        for parent_failure in (False, True):
            with (
                self.subTest(parent=parent_failure),
                tempfile.TemporaryDirectory() as name,
            ):
                root = Path(name)
                tests_root = root / "tests"
                tests_root.mkdir()
                teardown = "Suite Teardown    Fail    模拟收尾失败\n"
                (tests_root / "__init__.robot").write_text(
                    "*** Settings ***\n"
                    + (teardown if parent_failure else ""),
                    encoding="utf-8",
                )
                (tests_root / "cases.robot").write_text(
                    "*** Settings ***\nTest Tags    hardware    fixture\n"
                    + ("" if parent_failure else teardown)
                    + "*** Test Cases ***\n离线成功\n"
                    "    [Tags]    id:fixture.teardown\n    No Operation\n",
                    encoding="utf-8",
                )
                entries = discover_tests(tests_root)
                events = []
                with patch("libraries.execution.runner.PROJECT_ROOT", root):
                    completion = run_selected(
                        entries,
                        [entries[0].test_id],
                        events.append,
                        threading.Event(),
                        root / "output",
                    )
                self.assertEqual(
                    completion["counts"], dict(PASS=0, FAIL=1, SKIP=0)
                )
                self.assertTrue(completion["counts_final"])
                self.assertEqual(completion["tests"][0]["status"], "FAIL")
                self.assertEqual(completion["cleanup"]["status"], "failed")
                self.assertNotEqual(completion["exit_code"], 0)
                result = ExecutionResult(str(root / "output/output.xml"))
                self.assertEqual(result.statistics.total.failed, 1)
                self.assertEqual(events[-1]["counts"], completion["counts"])

    def test_selected_specialty_prepares_without_loading_other_adapters(self):
        """注册新专项即可传入参数和标题，未选择的 SNTP 适配不得加载。"""
        module = ModuleType("fixture_specialty")
        module.prepare = Mock(return_value=["fixture_value:ready"])
        entries = [Mock(test_id="fixture.only", tags={"hardware", "fixture"})]
        with (
            patch.dict("sys.modules", {module.__name__: module}),
            patch(
                "libraries.execution.specialties.SPECIALTIES",
                (
                    Specialty("sntp", "SNTP", "must_not_import"),
                    Specialty("fixture", "现场检查", module.__name__),
                ),
            ),
        ):
            prepared = prepare_run(
                entries, {"fixture.only"}, Path("out"), Path("root")
            )
        self.assertIn("fixture_value:ready", prepared.variables)
        self.assertIn("现场检查", prepared.report_title)
        module.prepare.assert_called_once_with(Path("out"), Path("root"))
