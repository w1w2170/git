"""验证停止请求、参数恢复及清理失败的结果分类。"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from libraries.errors import CleanupError, StopRequestedError
from libraries.sntp.evidence import EvidenceRecorder
from libraries.sntp.library import SntpLibrary
from libraries.sntp.product import parse_sntp_status, snapshot_configuration
from libraries.sntp.rig import HardwareRig
from libraries.sntp.settings import load_hardware_settings
from protocols.sntp.clock import ReferenceClock
from protocols.sntp.packet import NtpPacket, pack_timestamp
from unit_tests.scenario_fakes import EventTimeline, FakeClock


class RecoveryTests(unittest.TestCase):
    @patch("libraries.sntp.rig.require_credentials")
    def test_open_keeps_stop_and_cleanup_exception_identity(self, credentials):
        """准备阶段也须保留停止及清理失败身份，补充等待阶段之外的包装路径。"""
        settings = load_hardware_settings(
            Path(__file__).resolve().parents[1] / "config/lab_example.py"
        )
        for error in (StopRequestedError("停止"), CleanupError("恢复失败")):
            with (
                self.subTest(error=type(error).__name__),
                tempfile.TemporaryDirectory() as directory_name,
            ):
                rig = HardwareRig(settings, directory_name)
                rig.check_bindings = Mock(side_effect=error)
                rig.service_guard = Mock()
                with self.assertRaises(type(error)) as raised:
                    rig.open()
                self.assertIs(raised.exception, error)
                rig.service_guard.restore.assert_called_once()

    def test_recorder_failure_during_restore_still_releases_every_resource(
        self,
    ):
        """证据写盘失败也必须释放外设；补充现有源停止失败检查未覆盖的路径。"""
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig({}, directory_name)
            rig.console = Mock()
            rig.source = Mock()
            rig.service_guard = Mock()
            console, source = rig.console, rig.source
            output_text = (
                Path(__file__).parent / "fixtures/productSntpDisabled.txt"
            ).read_text(encoding="utf-8")
            rig.original_configuration = snapshot_configuration(
                parse_sntp_status(output_text)
            )
            rig.configuration_touched = True
            rig.status = Mock(return_value=rig.original_configuration)
            rig.recorder = Mock(side_effect=OSError("证据写入失败"))
            errors = rig.close()
            self.assertTrue(any("证据写入失败" in error for error in errors))
            source.stop.assert_called_once()
            console.close.assert_called_once()
            rig.service_guard.restore.assert_called_once()

    def test_stop_during_state_wait_remains_cancelled_in_case_result(self):
        """状态等待中的停止必须记为取消；覆盖 wait 之外的异常包装。"""
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig({}, directory_name)
            rig.source = Mock()

            def cancel_during_scenario(case_id, variant):
                (Path(directory_name) / "cancel.request").touch()
                rig.wait_state(dict(state="sync"), 1)

            rig.run_scenario = cancel_during_scenario
            keyword_library = SntpLibrary()
            keyword_library.rig = rig
            with self.assertRaises(StopRequestedError):
                keyword_library.run_scenario("TC-02", "0")
            self.assertEqual(
                keyword_library.results[-1]["test_outcome"], "cancelled"
            )

    def test_baseline_does_not_wrap_stop_or_cleanup_errors(self):
        """建立基线不能把停止及恢复失败改成业务失败，异常身份必须保留。"""
        for error in (StopRequestedError("停止"), CleanupError("恢复失败")):
            with (
                self.subTest(error=type(error).__name__),
                tempfile.TemporaryDirectory() as directory_name,
            ):
                rig = HardwareRig(
                    dict(
                        source_ip="192.168.2.10",
                        device_ip="192.168.2.254",
                    ),
                    directory_name,
                )
                rig.source = Mock()
                rig.configure = Mock()
                rig.counters = Mock(return_value={})
                rig.wait_state = Mock(side_effect=error)
                with self.assertRaises(type(error)) as raised:
                    rig.baseline()
                self.assertIs(raised.exception, error)

    def test_case_restore_exception_preserves_failure_and_stops_execution(
        self,
    ):
        """恢复直接抛异常也须留下原始结果；补充只返回错误列表的既有路径。"""
        with tempfile.TemporaryDirectory() as directory_name:
            keyword_library = SntpLibrary()
            keyword_library.rig = SimpleNamespace(
                recorder=EvidenceRecorder(directory_name),
                check_cancelled=Mock(),
                run_scenario=Mock(side_effect=AssertionError("业务失败")),
                restore=Mock(side_effect=OSError("恢复证据写入失败")),
            )
            with self.assertRaisesRegex(
                CleanupError, "业务失败.*证据写入失败"
            ):
                keyword_library.run_scenario("TC-02", "0")
            self.assertEqual(
                keyword_library.results[-1]["test_outcome"],
                "functionalFailure",
            )
            self.assertEqual(
                keyword_library.results[-1]["outcome"], "cleanupFailure"
            )

    def test_state_timeout_reports_expected_last_status_and_evidence(self):
        """设备未达预期必须失败，并保留最后状态，避免中文日志掩盖故障。"""
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig({}, directory_name)
            rig.source = Mock()
            rig.status = Mock(
                return_value=dict(state="freerun", reason="timeout")
            )
            with (
                patch("libraries.sntp.rig.time", FakeClock(0)),
                patch("libraries.sntp.rig.logger.info") as log_info,
                self.assertRaises(AssertionError) as raised,
            ):
                rig.wait_state(dict(state="sync", reason="source error"), 1)
            message = str(raised.exception)
            self.assertIn("上限 1 秒", message)
            self.assertIn("同步状态=已同步；守时原因=时间源异常", message)
            self.assertIn(
                "最后观察：同步状态=守时（依靠本地时钟走时）；守时原因=超时",
                message,
            )
            self.assertIn(str(Path(directory_name) / "serial.jsonl"), message)
            self.assertIn(str(Path(directory_name) / "sntp.jsonl"), message)
            self.assertEqual(log_info.call_count, 1)

    def test_cancellation_requests_stop_without_entering_next_wait(self):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig({}, directory_name)
            (Path(directory_name) / "cancel.request").touch()
            with self.assertRaises(StopRequestedError):
                rig.wait(lambda remaining: True, 1, "不应进入的等待")

    def test_source_stop_failure_still_restores_service(self):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig({}, directory_name)
            rig.source = Mock()
            rig.source.stop.side_effect = RuntimeError("源停止失败")
            rig.service_guard = Mock()
            errors = rig.close()
            self.assertTrue(errors)
            rig.service_guard.restore.assert_called_once()

    def test_original_failure_is_preserved_when_cleanup_also_fails(self):
        with tempfile.TemporaryDirectory() as directory_name:
            recorder = EvidenceRecorder(directory_name)
            rig = SimpleNamespace(
                recorder=recorder,
                check_cancelled=Mock(),
                run_scenario=Mock(side_effect=AssertionError("原始断言失败")),
                restore=Mock(return_value=["恢复命令失败"]),
            )
            keyword_library = SntpLibrary()
            keyword_library.rig = rig
            with self.assertRaisesRegex(
                AssertionError, "原始断言失败.*恢复命令失败"
            ):
                keyword_library.run_scenario("TC-02", "0")
            self.assertEqual(
                keyword_library.results[0]["test_outcome"], "functionalFailure"
            )
            self.assertEqual(
                keyword_library.results[0]["outcome"], "cleanupFailure"
            )

    def test_date_cleanup_resynchronizes_without_changing_timezone(self):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig(dict(source_ip="192.168.2.10"), directory_name)
            rig.console = Mock()
            rig.source = Mock()
            disabled_output = (
                Path(__file__).parent / "fixtures/productSntpDisabled.txt"
            ).read_text(encoding="utf-8")
            rig.original_configuration = snapshot_configuration(
                parse_sntp_status(disabled_output)
            )
            rig.configuration_touched = True
            rig.clock_touched = True
            rig.status = Mock(return_value=rig.original_configuration)
            rig.wait_state = Mock()
            rig.assert_clock_near_source = Mock()
            self.assertEqual(rig.restore(), [])
            rig.source.clock.set_offset.assert_called_once_with(0)
            rig.wait_state.assert_called_once_with(
                dict(state="sync", time_source="sntp"), 8
            )
            rig.assert_clock_near_source.assert_called_once_with()
            synchronization_commands = rig.console.configure.call_args.args[0]
            self.assertIn("sntp client enable", synchronization_commands)
            commands = synchronization_commands + [
                entry.args[0] for entry in rig.console.execute.call_args_list
            ]
            self.assertFalse(
                any(
                    command.startswith("clock timezone")
                    for command in commands
                )
            )
            self.assertFalse(rig.clock_touched)
            self.assertFalse(rig.configuration_touched)

    def test_cleanup_uses_post_sync_requests_without_hiding_clock_failures(
        self,
    ):
        """旧请求不能误报恢复失败；缺少新请求或新 T3 错误仍须失败。"""
        for fault in (None, "missingRequest", "wrongClock"):
            with (
                self.subTest(fault=fault),
                tempfile.TemporaryDirectory() as directory_name,
            ):
                clock = FakeClock()
                clock.install(self, "libraries.sntp.rig")
                timeline = EventTimeline(clock)
                rig = HardwareRig(
                    dict(source_ip="192.168.2.10"), directory_name
                )
                rig.console = Mock()
                rig.source = Mock()
                rig.source.clock = ReferenceClock(time_source=clock)
                rig.source.cursor.side_effect = timeline.cursor
                rig.source.events_since.side_effect = timeline.events_since
                output_text = (
                    Path(__file__).parent / "fixtures/productSntpDisabled.txt"
                ).read_text(encoding="utf-8")
                rig.original_configuration = snapshot_configuration(
                    parse_sntp_status(output_text)
                )
                rig.configuration_touched = rig.clock_touched = True
                rig.read_configuration_with_temporary_mode = Mock(
                    return_value=rig.original_configuration
                )
                rig.wait_state = Mock()
                rig.status = Mock(return_value=dict(mode="unicast"))
                # 首份恢复应答已纠正 CLI 时钟，其请求仍携带快两小时的旧 T3。
                rig.clock = Mock(
                    side_effect=lambda: dict(utc_seconds=clock.time())
                )
                for sequence, elapsed, offset in (
                    (1, 0, 7200),
                    (11, 1, 7200 if fault == "wrongClock" else 0),
                ):
                    if sequence == 11 and fault == "missingRequest":
                        continue
                    timeline.events.append(
                        dict(
                            sequence=sequence,
                            kind="request",
                            monotonic=clock.monotonic() + elapsed,
                            utc=clock.time() + elapsed,
                            raw_hex=NtpPacket(
                                mode=3,
                                transmit=pack_timestamp(
                                    clock.time() + elapsed + offset
                                ),
                            )
                            .encode()
                            .hex(),
                        )
                    )
                errors = rig.restore()
                if fault is None:
                    self.assertEqual(errors, [])
                    self.assertFalse(rig.clock_touched)
                    self.assertGreaterEqual(clock.monotonic(), 11)
                else:
                    expected = (
                        "新单播请求" if fault == "missingRequest" else "T3"
                    )
                    self.assertTrue(any(expected in error for error in errors))
                    self.assertTrue(rig.clock_touched)

    def test_one_restore_command_failure_does_not_prevent_other_commands(self):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig({}, directory_name)
            rig.console = Mock()
            disabled_output = (
                Path(__file__).parent / "fixtures/productSntpDisabled.txt"
            ).read_text(encoding="utf-8")
            rig.original_configuration = snapshot_configuration(
                parse_sntp_status(disabled_output)
            )
            rig.configuration_touched = True
            rig.status = Mock(return_value=rig.original_configuration)
            rig.console.execute.side_effect = [RuntimeError("单命令失败")] + [
                None
            ] * 9
            errors = rig.restore()
            self.assertTrue(errors)
            self.assertEqual(rig.console.execute.call_count, 10)
