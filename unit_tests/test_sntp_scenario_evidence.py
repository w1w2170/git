"""验证异常流量未实际形成或恢复失败时，场景不能通过；不连接设备。"""

import tempfile
import unittest
from unittest.mock import Mock

from libraries.errors import ScenarioParameterError
from unit_tests.scenario_fakes import (
    BroadcastBurstTraffic,
    FakeClock,
    LateDuplicateTraffic,
    scenario_rig,
)


class ScenarioEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output_directory = directory.name
        self.clock = FakeClock(monotonic_seconds=10.1, advance_utc=False)
        self.clock.install(
            self, "libraries.sntp.rig", "libraries.sntp.scenarios.packets"
        )

    def prepare_scenario(self, failure=None, receive_delta=3):
        traffic = LateDuplicateTraffic(self.clock, failure, receive_delta)
        rig = scenario_rig(self.output_directory, traffic.timeline)
        traffic.source = rig.source
        rig.source.configure.side_effect = traffic.configure
        rig.source.reply.side_effect = traffic.reply
        rig.wait = Mock(side_effect=traffic.wait_once)
        rig.observe = Mock(side_effect=traffic.observe)
        rig.counters = Mock(side_effect=traffic.counters)
        status_data = dict(
            state="sync",
            time_source="sntp",
            alarms=("N", "N", "N"),
            operation_status="local system clock synchronized",
        )
        rig.status = Mock(return_value=status_data)
        rig.wait_state = Mock(return_value=status_data)
        rig.assert_clock_near_source = Mock(
            return_value=dict(utc_seconds=self.clock.anchor_utc + 7200)
        )
        return rig

    def test_late_duplicate_records_correlated_exposure_and_recovery(self):
        """迟到和重复包须关联同一真实请求，并记录后续正常校时的结果。"""
        rig = self.prepare_scenario()
        rig.run_scenario("TC-11", "lateDuplicate")
        evidence = rig.recorder.call_args.args[0]
        self.assertEqual(
            (evidence["reply_count"], evidence["duplicate_count"]), (1, 2)
        )
        self.assertGreaterEqual(evidence["reply_delay_seconds"], 3)
        self.assertGreaterEqual(evidence["receive_delta"], 1)
        self.assertTrue(evidence["same_payload"])
        self.assertTrue(evidence["observations"])
        self.assertTrue(evidence["recovered"])
        self.assertEqual(rig.samples.call_count, 2)
        self.assertEqual(rig.assert_clock_near_source.call_count, 2)

    def test_late_duplicate_requires_an_actual_request(self):
        """没有捕获真实请求就不能宣称形成迟到应答场景。"""
        rig = self.prepare_scenario(failure="noRequest")
        with self.assertRaisesRegex(AssertionError, "真实请求"):
            rig.run_scenario("TC-11", "lateDuplicate")
        self.assertFalse(rig.recorder.call_args.args[0]["recovered"])

    def test_late_duplicate_rejects_invalid_send_evidence(
        self,
    ):
        """发送数量、请求关联或迟到时间不符时须失败。"""
        failures = (
            "missingDuplicate",
            "scheduledOnly",
            "wrongRequest",
            "staleEvents",
            "changedDuplicate",
            "tooEarly",
        )
        for failure in failures:
            with self.subTest(failure=failure):
                rig = self.prepare_scenario(failure=failure)
                with self.assertRaises(AssertionError):
                    rig.run_scenario("TC-11", "lateDuplicate")
                rig.samples.assert_not_called()
                self.assertFalse(rig.recorder.call_args.args[0]["recovered"])

    def test_late_duplicate_does_not_require_accepting_or_counting_old_packets(
        self,
    ):
        """旧包处理只观察诊断计数，业务通过取决于新正常报文能否校时。"""
        rig = self.prepare_scenario(receive_delta=0)
        rig.run_scenario("TC-11", "lateDuplicate")
        self.assertEqual(rig.recorder.call_args.args[0]["receive_delta"], 0)
        self.assertTrue(rig.recorder.call_args.args[0]["recovered"])

    def test_recovery_needs_fresh_samples_and_synchronized_state(self):
        """恢复必须有新报文和正确同步状态，不能沿用异常前的旧证据。"""
        for step in ("samples", "wait_state"):
            with self.subTest(step=step):
                rig = self.prepare_scenario()
                getattr(rig, step).side_effect = AssertionError("恢复失败")
                with self.assertRaisesRegex(AssertionError, "恢复失败"):
                    rig.run_scenario("TC-11", "lateDuplicate")
                self.assertFalse(rig.recorder.call_args.args[0]["recovered"])


class BroadcastBurstTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output_directory = directory.name
        self.clock = FakeClock()
        self.clock.install(
            self, "libraries.sntp.rig", "libraries.sntp.scenarios.stability"
        )

    def prepare_scenario(self, failure=None, receive_delta=1, negative=False):
        traffic = BroadcastBurstTraffic(
            self.clock, failure, -7200 if negative else 7200
        )
        rig = scenario_rig(self.output_directory, traffic.timeline)
        traffic.source_clock = rig.source.clock
        rig.source.schedule_raw.side_effect = traffic.schedule_raw
        rig.clock = Mock(side_effect=traffic.clock)
        rig.status = Mock(side_effect=traffic.status)
        rig.counters = Mock(
            side_effect=[
                dict(SntpPktClientResponseRx=100),
                dict(SntpPktClientResponseRx=100 + receive_delta),
            ]
        )
        if failure in ("normalSamples", "followupSamples"):
            rig.samples.side_effect = (
                [AssertionError("正常新样本缺失")]
                if failure == "normalSamples"
                else [None, AssertionError("后续新样本缺失")]
            )
        if failure in ("normalClock", "followupClock"):
            rig.assert_clock_near_source = Mock(
                side_effect=[AssertionError("时钟未跟随")]
                if failure == "normalClock"
                else [{}, AssertionError("时钟未跟随")]
            )
        return rig

    def test_negative_burst_uses_actual_negative_target_and_followup(self):
        """慢两小时的密集广播须实际携带负向目标，并验证后续小幅校时。"""
        rig = self.prepare_scenario(negative=True)
        rig.run_scenario("TC-15", "broadcastBurstNegative")
        evidence = rig.recorder.call_args.args[0]
        self.assertEqual(evidence["direction"], -1)
        self.assertTrue(evidence["recovered"])
        rig.source.clock.set_offset.assert_called_once_with(-7200)

    def test_burst_checks_clock_and_new_calibration_with_diagnostic_counts(
        self,
    ):
        """密集广播按实际时钟与新校时判定，接收数量只作诊断。"""
        for receive_delta in (0, 1):
            with self.subTest(receive_delta=receive_delta):
                rig = self.prepare_scenario(receive_delta=receive_delta)
                rig.run_scenario("TC-15", "broadcastBurst")
                evidence = rig.recorder.call_args.args[0]
                self.assertEqual(evidence["kind"], "broadcastBurstEvidence")
                self.assertEqual(evidence["sent_packet_count"], 40)
                self.assertLess(evidence["send_span_seconds"], 1)
                self.assertTrue(evidence["same_target"])
                self.assertEqual(evidence["receive_delta"], receive_delta)
                observations = evidence["observations"]
                self.assertGreaterEqual(
                    observations[-1]["monotonic"]
                    - observations[0]["monotonic"],
                    4,
                )
                self.assertEqual(
                    evidence["followup_accepted_offset"]["offset_ms"], 500
                )
                self.assertEqual(
                    evidence["followup_converged_offset"]["offset_ms"], 0
                )
                self.assertTrue(evidence["recovered"])
                rig.source.clock.set_offset.assert_called_once_with(7200)
                rig.source.clock.shift.assert_called_once_with(0.5)
                rig.initial_client.assert_called_once_with("broadcast")
                rig.configure.assert_not_called()
                self.assertEqual(rig.samples.call_count, 2)

    def test_burst_rejects_incomplete_unrelated_changed_or_slow_stimulus(self):
        """报文不足、批次不符、负载变化或发送太慢都不能当成40包密集广播。"""
        for failure in (
            "missingSend",
            "scheduledOnly",
            "wrongBatch",
            "staleEvents",
            "slowBurst",
            "changedPacket",
        ):
            with self.subTest(failure=failure):
                rig = self.prepare_scenario(failure=failure)
                with self.assertRaises(AssertionError):
                    rig.run_scenario("TC-15", "broadcastBurst")
                self.assertFalse(rig.recorder.call_args.args[0]["recovered"])
                rig.source.clock.shift.assert_not_called()

    def test_receive_increment_cannot_replace_arrival_at_clock_target(self):
        """即使接收计数增加，设备没有到达目标时间也必须失败。"""
        rig = self.prepare_scenario(failure="wrongTarget")
        with self.assertRaisesRegex(AssertionError, "到达本批广播目标时间"):
            rig.run_scenario("TC-15", "broadcastBurst")
        self.assertFalse(rig.recorder.call_args.args[0]["recovered"])
        rig.samples.assert_not_called()

    def test_unknown_variant_cannot_fall_through_to_lifecycle_cycles(self):
        rig = self.prepare_scenario()
        with self.assertRaisesRegex(ScenarioParameterError, "数据集参数无效"):
            rig.run_scenario("TC-15", "unknown")
        rig.initial_client.assert_not_called()
        rig.source.configure.assert_not_called()

    def test_intermediate_forward_or_backward_clock_jump_cannot_pass(self):
        """观察中途出现异常前跳或后退时须失败，不能只比较窗口首尾。"""
        for failure in ("clockJump", "clockBackwards"):
            with self.subTest(failure=failure):
                rig = self.prepare_scenario(failure=failure)
                with self.assertRaisesRegex(
                    AssertionError, "偏离目标自然走时"
                ):
                    rig.run_scenario("TC-15", "broadcastBurst")
                evidence = rig.recorder.call_args.args[0]
                self.assertFalse(evidence["observations"][-1]["within_target"])
                self.assertFalse(evidence["recovered"])

    def test_followup_needs_new_samples_state_and_offset_convergence(self):
        """后续校时须有新样本、同步状态及偏差缩小，缺少任一项不能通过。"""
        for failure in (
            "normalSamples",
            "followupSamples",
            "ignoreNewOffset",
            "neverConverges",
            "notSync",
            "normalClock",
            "followupClock",
        ):
            with self.subTest(failure=failure):
                rig = self.prepare_scenario(failure=failure)
                with self.assertRaises(AssertionError):
                    rig.run_scenario("TC-15", "broadcastBurst")
                evidence = rig.recorder.call_args.args[0]
                self.assertFalse(evidence["recovered"])
                self.assertTrue(evidence["observations"])
