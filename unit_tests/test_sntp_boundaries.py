"""验证日期准备及跨界判定，拒绝未校时、旧报文和仅自然走时。"""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, call

from robot.running import TestSuiteBuilder

from libraries.sntp.datasets import scenario_for_test
from libraries.sntp.scenarios import ScenarioRig
from protocols.sntp.packet import NtpPacket, pack_timestamp
from unit_tests.scenario_fakes import FakeClock


class RolloverTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output_directory = directory.name
        self.boundary_utc = datetime(
            2036, 2, 7, 6, 28, 16, tzinfo=timezone.utc
        ).timestamp()
        self.host_utc = 1700000000
        FakeClock(20, advance_utc=False).install(self, "libraries.sntp.rig")

    def prepare_synchronization(self, mode, phase):
        rig = ScenarioRig({}, self.output_directory)
        rig.source = Mock()
        rig.source.cursor.return_value = 10
        rig.recorder = Mock(output_root=rig.recorder.output_root)
        reference_utc = self.boundary_utc + (-2 if phase == "before" else 5)
        rig.source.clock.now.return_value = reference_utc
        rig.clock = Mock(
            return_value=dict(utc_seconds=reference_utc, monotonic=20)
        )
        rig.measure_clock_phase = Mock(
            return_value=dict(
                lower=reference_utc - 20 - 0.02,
                upper=reference_utc - 20 + 0.02,
            )
        )
        rig.status = Mock(
            return_value=dict(
                state="sync",
                time_source="sntp",
                alarms=("N", "N", "N"),
                operation_status="local system clock synchronized",
                offset_ms=0,
                mode=mode,
            )
        )
        rig.counters = Mock(
            side_effect=[dict(SntpPktClientResponseRx=10)]
            + [dict(SntpPktClientResponseRx=12)] * 3
        )
        sample_times = [reference_utc - 1, reference_utc]
        events = [
            dict(
                raw_hex=NtpPacket(
                    mode=4 if mode == "unicast" else 5,
                    transmit=pack_timestamp(value),
                )
                .encode()
                .hex()
            )
            for value in sample_times
        ]
        request = dict(
            utc=self.host_utc,
            raw_hex=NtpPacket(mode=3, transmit=pack_timestamp(reference_utc))
            .encode()
            .hex(),
        )
        rig.source.events_since.side_effect = lambda cursor, kind: (
            [request] if kind == "request" else events
        )

        def wait_once(
            predicate, timeout_seconds, description, interval_seconds=0.2
        ):
            result = predicate(timeout_seconds)
            if not result:
                raise AssertionError("模拟等待未满足：" + description)
            return result

        rig.wait = Mock(side_effect=wait_once)
        return rig

    def test_both_modes_confirm_sntp_on_each_side_of_boundary(self):
        """单播和广播均在日期边界前后检查新报文、同步状态及设备时钟。"""
        for mode in ("unicast", "broadcast"):
            for phase in ("before", "after"):
                with self.subTest(mode=mode, phase=phase):
                    rig = self.prepare_synchronization(mode, phase)
                    result = rig.rollover_synchronization(
                        mode, "era2036", phase, self.boundary_utc
                    )
                    self.assertEqual(result, rig.clock.return_value)
                    event = rig.recorder.call_args.args[0]
                    self.assertEqual(event["kind"], "timeBoundarySync")
                    self.assertEqual(
                        (event["phase"], event["mode"]), (phase, mode)
                    )
                    self.assertGreater(event["after_rx"], event["before_rx"])

    def test_missing_packets_fail_but_receive_counter_is_diagnostic(self):
        """边界前后缺少新发送报文须失败，接收计数不作为校时成功的替代。"""
        for mode in ("unicast", "broadcast"):
            rig = self.prepare_synchronization(mode, "after")
            rig.source.events_since.side_effect = None
            rig.source.events_since.return_value = []
            with self.assertRaisesRegex(AssertionError, "新校时报文"):
                rig.rollover_synchronization(
                    mode, "era2036", "after", self.boundary_utc
                )
            rig = self.prepare_synchronization(mode, "after")
            rig.counters.side_effect = None
            rig.counters.return_value = dict(SntpPktClientResponseRx=10)
            rig.rollover_synchronization(
                mode, "era2036", "after", self.boundary_utc
            )

    def test_unsynchronized_state_or_uncorrected_offset_cannot_pass(self):
        failures = (
            dict(state="freerun"),
            dict(time_source="local"),
            dict(offset_ms=500),
            dict(operation_status="server 1 not synchronized"),
        )
        for mode in ("unicast", "broadcast"):
            for overrides in failures:
                with self.subTest(mode=mode, overrides=overrides):
                    rig = self.prepare_synchronization(mode, "after")
                    rig.status.return_value.update(overrides)
                    with self.assertRaisesRegex(
                        AssertionError, "模拟等待未满足"
                    ):
                        rig.rollover_synchronization(
                            mode, "era2036", "after", self.boundary_utc
                        )

    def test_clock_that_simply_runs_five_seconds_behind_cannot_pass(self):
        """设备一直慢5秒自然走时不能冒充跨界前首次校时成功。"""
        for mode in ("unicast", "broadcast"):
            with self.subTest(mode=mode):
                rig = self.prepare_synchronization(mode, "before")
                rig.clock.return_value["utc_seconds"] -= 5
                with self.assertRaisesRegex(AssertionError, "设备时钟未跟随"):
                    rig.rollover_synchronization(
                        mode, "era2036", "before", self.boundary_utc
                    )

    def test_packets_from_other_side_of_boundary_cannot_pass(self):
        """边界前后的证据须来自对应时段，不能复用另一侧的报文。"""
        for mode in ("unicast", "broadcast"):
            for phase in ("before", "after"):
                with self.subTest(mode=mode, phase=phase):
                    rig = self.prepare_synchronization(
                        mode, "after" if phase == "before" else "before"
                    )
                    with self.assertRaisesRegex(
                        AssertionError, "另一侧或无效的时间戳"
                    ):
                        rig.rollover_synchronization(
                            mode, "era2036", phase, self.boundary_utc
                        )

    def test_rollover_requires_post_boundary_calibration_to_succeed(self):
        """跨界后还须实际采纳新增0.5秒偏差，仅跨过日期不能通过。"""
        dates = {
            "era2036": (2036, 2, 7, 6, 28, 16),
            "unix2038": (2038, 1, 19, 3, 14, 8),
        }
        for mode in ("unicast", "broadcast"):
            for boundary_name, date_parts in dates.items():
                for fail_after_boundary in (False, True):
                    with self.subTest(
                        mode=mode,
                        boundary=boundary_name,
                        fail_after=fail_after_boundary,
                    ):
                        rig = ScenarioRig({}, self.output_directory)
                        boundary_utc = datetime(
                            *date_parts, tzinfo=timezone.utc
                        ).timestamp()
                        rig.source = Mock()
                        rig.source.clock.now.return_value = boundary_utc - 5
                        rig.console = Mock()
                        rig.configure = Mock()
                        rig.initial_client = Mock()
                        rig.accepted_offset = Mock()
                        before = dict(
                            utc_seconds=boundary_utc - 5, monotonic=10
                        )
                        after = dict(
                            utc_seconds=boundary_utc + 4.5, monotonic=19
                        )
                        rig.observe = Mock(
                            return_value=[
                                dict(
                                    utc_seconds=boundary_utc + 2, monotonic=17
                                )
                            ]
                        )
                        rig.rollover_synchronization = Mock(
                            side_effect=[
                                before,
                                AssertionError("边界后未成功校时")
                                if fail_after_boundary
                                else after,
                            ]
                        )
                        if fail_after_boundary:
                            with self.assertRaisesRegex(
                                AssertionError, "边界后未成功校时"
                            ):
                                rig.run_scenario(
                                    "TC-16", f"{mode}:{boundary_name}"
                                )
                        else:
                            rig.run_scenario(
                                "TC-16", f"{mode}:{boundary_name}"
                            )
                        rig.source.clock.shift.assert_called_once_with(0.5)
                        rig.accepted_offset.assert_called_once_with(0.5)
                        self.assertEqual(
                            rig.rollover_synchronization.call_args_list,
                            [
                                call(
                                    mode, boundary_name, "before", boundary_utc
                                ),
                                call(
                                    mode, boundary_name, "after", boundary_utc
                                ),
                            ],
                        )


class DateBoundaryTests(unittest.TestCase):
    def setUp(self):
        suite = TestSuiteBuilder().build(
            str(
                Path(__file__).resolve().parents[1]
                / "tests/sntp/16__TC-16_特殊日期跨越与闰秒通知处理.robot"
            )
        )
        self.variants = [scenario_for_test(test)[1] for test in suite.tests]

    def test_preparation_keeps_utc_source_and_writes_china_date(self):
        targets = {
            "positiveLeap": (
                (2030, 6, 30, 23, 59, 40),
                "clock datetime 2030 7 1 7 59 40",
            ),
            "negativeLeap": (
                (2030, 12, 31, 23, 59, 40),
                "clock datetime 2031 1 1 7 59 40",
            ),
            "outsidePlus": (
                (2030, 5, 1, 12, 0, 0),
                "clock datetime 2030 5 1 20 0 0",
            ),
            "outsideMinus": (
                (2030, 5, 1, 12, 0, 0),
                "clock datetime 2030 5 1 20 0 0",
            ),
            "clearInvalid": (
                (2030, 6, 30, 23, 59, 40),
                "clock datetime 2030 7 1 7 59 40",
            ),
            "clearDisabled": (
                (2030, 6, 30, 23, 59, 40),
                "clock datetime 2030 7 1 7 59 40",
            ),
            "era2036": (
                (2036, 2, 7, 6, 28, 1),
                "clock datetime 2036 2 7 14 27 56",
            ),
            "unix2038": (
                (2038, 1, 19, 3, 13, 53),
                "clock datetime 2038 1 19 11 13 48",
            ),
        }
        targets.update(
            era2036Fraction=(
                (2036, 2, 7, 6, 28, 16, 500000),
                "clock datetime 2036 2 7 14 28 11",
            ),
            overflow2038=(
                (2038, 1, 19, 3, 14, 18),
                "clock datetime 2038 1 19 11 14 13",
            ),
        )
        for variant in self.variants:
            mode, boundary_name = variant.split(":")
            date_parts, expected_command = targets[boundary_name]
            with (
                self.subTest(variant=variant),
                tempfile.TemporaryDirectory() as directory_name,
            ):
                rig = ScenarioRig({}, directory_name)
                rig.source = Mock()
                rig.console = Mock()
                rig.configure = Mock()
                rig.resume = Mock()
                # 在日期准备完成后截断，避免等待或访问设备。
                rig.initial_client = Mock(
                    side_effect=RuntimeError("日期准备完成")
                )
                with self.assertRaisesRegex(RuntimeError, "日期准备完成"):
                    rig.run_scenario("TC-16", variant)
                target_utc = datetime(
                    *date_parts, tzinfo=timezone.utc
                ).timestamp()
                rig.source.clock.set_target.assert_called_once_with(target_utc)
                rig.console.execute.assert_called_once_with(expected_command)
                rig.configure.assert_called_once_with(
                    ["no sntp client enable", "sntp server disable"]
                )
                rig.initial_client.assert_called_once_with(mode)
                self.assertTrue(rig.clock_touched)
