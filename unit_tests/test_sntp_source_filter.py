"""保护错误来源未实际形成及恢复只显示同步时的假通过；不连接设备。"""

import tempfile
import unittest
from unittest.mock import Mock

from libraries.sntp.scenarios import ScenarioRig
from protocols.sntp.packet import NtpPacket, pack_timestamp
from protocols.sntp.server import SntpSource
from unit_tests.scenario_fakes import EventTimeline, FakeClock
from unit_tests.test_switch_models import SITE_SETTINGS


class BroadcastSourceFilterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.clock = FakeClock()
        self.clock.install(self, "libraries.sntp.scenarios.synchronization")
        self.rig = ScenarioRig(SITE_SETTINGS, directory.name)
        self.rig.source = Mock(spec=SntpSource)
        self.rig.source.clock = Mock()
        self.rig.baseline = Mock()
        self.rig.broadcast_receive_baseline = Mock(return_value=100)
        self.rig.counters = Mock(
            return_value=dict(SntpPktClientResponseRx=100)
        )
        self.rig.check_real_time_unchanged = Mock()
        self.rig.resume = Mock(return_value=20)
        self.rig.samples = Mock()
        self.rig.assert_clock_near_source = Mock(
            return_value=dict(utc_seconds=self.clock.time())
        )
        self.rig.recorder = Mock()
        self.source = Mock(spec=SntpSource)
        self.source.configure.return_value = 10
        self.timeline = EventTimeline(self.clock)
        self.source.events_since.side_effect = self.timeline.events_since
        self.rig.auxiliary_source = Mock(return_value=self.source)

    def run_filter(self, variant="wrongIp", fault=None):
        def wait_state(expected, timeout):
            if expected["state"] != "freerun":
                return expected
            start = self.clock.monotonic()
            source_ip = (
                SITE_SETTINGS["secondary_source_ip"]
                if variant == "wrongIp"
                else SITE_SETTINGS["source_ip"]
            )
            source_port = 123 if variant == "wrongIp" else 124
            for index in range(0 if fault == "noSend" else 2):
                if fault == "single" and index:
                    continue
                sent_at = start + 0.1 + index
                target = self.clock.time() + sent_at - start + 7200
                packet = NtpPacket(
                    mode=5,
                    transmit=pack_timestamp(
                        target - 7200 if fault == "wrongTime" else target
                    ),
                )
                self.timeline.events.append(
                    dict(
                        sequence=9 if fault == "stale" else 11 + index,
                        kind="scheduled"
                        if fault == "scheduledOnly"
                        else "broadcast",
                        monotonic=sent_at,
                        source=[
                            source_ip,
                            source_port + (1 if fault == "wrongSource" else 0),
                        ],
                        peer=[SITE_SETTINGS["broadcast_address"], 123],
                        raw_hex=packet.encode().hex(),
                    )
                )
            self.clock.sleep(3)
            return expected

        self.rig.wait_state = Mock(side_effect=wait_state)
        self.rig.run_scenario("TC-05", variant)

    def test_both_wrong_sources_require_actual_broadcasts_and_fresh_recovery(
        self,
    ):
        """错误地址与错误端口均记录发送批次，恢复须有新报文和独立时钟。"""
        for variant in ("wrongIp", "wrongPort"):
            with self.subTest(variant=variant):
                self.timeline.events.clear()
                self.run_filter(variant)
                evidence = self.rig.recorder.call_args.args[0]
                self.assertEqual(len(evidence["sent_events"]), 2)
                self.assertTrue(evidence["recovered"])
                self.rig.samples.assert_called_with(2, 20)
                self.assertEqual(
                    evidence["recovery_clock"],
                    self.rig.assert_clock_near_source.return_value,
                )

    def test_absent_scheduled_historical_or_incomplete_stimulus_cannot_pass(
        self,
    ):
        """没有本轮多报文刺激时，设备自然超时不能证明来源过滤正确。"""
        for fault in ("noSend", "scheduledOnly", "stale", "single"):
            with self.subTest(fault=fault):
                self.timeline.events.clear()
                self.rig.samples.reset_mock()
                with self.assertRaisesRegex(AssertionError, "实际发送"):
                    self.run_filter(fault=fault)
                evidence = self.rig.recorder.call_args.args[0]
                self.assertFalse(evidence["recovered"])
                self.rig.samples.assert_not_called()

    def test_sent_packets_must_use_expected_source_and_wrong_time(self):
        """发了包仍须核对来源及错误时间，普通广播不能充当异常刺激。"""
        for fault in ("wrongSource", "wrongTime"):
            with self.subTest(fault=fault):
                self.timeline.events.clear()
                with self.assertRaises(AssertionError):
                    self.run_filter(fault=fault)
                self.assertFalse(
                    self.rig.recorder.call_args.args[0]["recovered"]
                )

    def test_recovery_cannot_pass_without_new_samples_or_clock_following(self):
        """恢复仅显示 sync 时，新样本缺失或时钟未跟随均须失败并保留刺激。"""
        for step in ("samples", "assert_clock_near_source"):
            with self.subTest(step=step):
                self.timeline.events.clear()
                method = getattr(self.rig, step)
                method.side_effect = AssertionError("模拟恢复校时失败")
                with self.assertRaisesRegex(AssertionError, "恢复校时失败"):
                    self.run_filter()
                evidence = self.rig.recorder.call_args.args[0]
                self.assertEqual(len(evidence["sent_events"]), 2)
                self.assertFalse(evidence["recovered"])
                method.side_effect = None
