"""覆盖正常广播在途误报、错误 Mode 处理及空包的实际发送与时钟保护。"""

import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from libraries.errors import WaitTimeoutError
from protocols.sntp.packet import NtpPacket, pack_timestamp
from unit_tests.scenario_fakes import EventTimeline, FakeClock, scenario_rig


class BroadcastModeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.clock = FakeClock()
        self.clock.install(
            self, "libraries.sntp.rig", "libraries.sntp.scenarios.packets"
        )
        self.timeline = EventTimeline(self.clock)
        self.rig = scenario_rig(directory.name, self.timeline)
        self.state = SimpleNamespace(
            response_rx=7005,
            normal_arrival=self.clock.monotonic() + 0.03,
            fault=None,
            injected=False,
        )
        self.rig.counters = Mock(side_effect=self.read_counters)
        self.rig.clock = Mock(side_effect=self.read_clock)
        self.rig.source.configure.side_effect = self.configure_source

    def read_counters(self):
        """返回查询开始的快照，在串口输出期间处理最后一份正常广播。"""
        state = self.state
        if state.fault == "neverSettles":
            state.response_rx += 1
        response_rx = state.response_rx
        self.clock.sleep(0.125)
        if (
            state.normal_arrival is not None
            and self.clock.monotonic() >= state.normal_arrival
        ):
            state.response_rx += 1
            state.normal_arrival = None
        return dict(SntpPktClientResponseRx=response_rx)

    def configure_source(self, options=None, **settings):
        cursor = self.timeline.cursor()
        if settings.get("clock_shift_seconds") is not None:
            self.rig.source.clock.shift(settings["clock_shift_seconds"])
        if options is None:
            return cursor
        self.state.injected = True
        if self.state.fault == "acceptMode":
            self.state.response_rx += 1
        if self.state.fault == "missingSend":
            return cursor
        for index in range(4):
            self.timeline.events.append(
                dict(
                    kind="broadcast",
                    sequence=11 + index,
                    monotonic=self.clock.monotonic() + index,
                    raw_hex=NtpPacket(
                        mode=5
                        if self.state.fault == "wrongMode"
                        else options.mode,
                        transmit=pack_timestamp(
                            self.rig.source.clock.now() + index
                        ),
                    )
                    .encode()
                    .hex(),
                )
            )
        return cursor

    def read_clock(self):
        utc = self.clock.time()
        return dict(
            query_start_utc=utc,
            query_end_utc=utc,
            utc_seconds=utc + (7200 if self.state.fault == "clockJump" else 0),
        )

    def run_mode(self, value=3):
        self.rig.run_scenario("TC-07", f"broadcast:mode:{value}:on")

    def evidence(self):
        return self.rig.recorder.call_args.args[0]

    def test_inflight_normal_broadcast_is_excluded_from_rejection_window(self):
        """复现 7005 快照之后才计入正常广播的竞争，不能误判异常包被采纳。"""
        self.run_mode()
        evidence = self.evidence()
        self.assertEqual(evidence["before_rx"], 7006)
        self.assertEqual(evidence["after_rx"], 7006)
        self.assertGreaterEqual(len(evidence["sent_sequences"]), 3)
        self.assertTrue(evidence["clock_unchanged"])

    def test_accepting_one_wrong_mode_packet_still_fails(self):
        """隔离正常流量后，只要错误报文增加一次有效接收计数仍须失败。"""
        self.state.fault = "acceptMode"
        with self.assertRaisesRegex(AssertionError, "客户端接收路径"):
            self.run_mode(value=4)
        self.assertEqual(self.evidence()["after_rx"], 7007)
        self.assertEqual(self.evidence()["before_rx"], 7006)

    def test_wrong_time_cannot_pass_even_when_receive_count_is_unchanged(self):
        """独立时钟断言继续保护错误时间被采纳的实际故障。"""
        self.state.fault = "clockJump"
        with self.assertRaisesRegex(AssertionError, "设备时间跟随"):
            self.run_mode()
        self.assertGreaterEqual(len(self.evidence()["sent_sequences"]), 3)

    def test_missing_actual_wrong_mode_packets_cannot_pass(self):
        """计数不变不能代替实际注入，时间源未发包时须失败。"""
        self.state.fault = "missingSend"
        self.state.normal_arrival = None
        with self.assertRaisesRegex(AssertionError, "实际发送"):
            self.run_mode()

    def test_normal_packets_cannot_replace_wrong_mode_send_evidence(self):
        """发送记录即使数量足够，也必须属于本轮指定的错误 Mode。"""
        self.state.fault = "wrongMode"
        self.state.normal_arrival = None
        with self.assertRaisesRegex(AssertionError, "实际发送"):
            self.run_mode()

    def test_unstable_baseline_times_out_before_injecting_wrong_time(self):
        """外部流量持续改变基准时必须有界失败，不把不确定基准用于判定。"""
        self.state.fault = "neverSettles"
        with self.assertRaisesRegex(WaitTimeoutError, "接收计数"):
            self.run_mode()
        self.assertFalse(self.state.injected)
        self.rig.source.clock.shift.assert_not_called()
        self.assertTrue(self.evidence()["baseline_observations"])


class EmptyPacketTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.clock = FakeClock()
        self.clock.install(
            self, "libraries.sntp.rig", "libraries.sntp.scenarios.packets"
        )
        self.timeline = EventTimeline(self.clock)
        self.rig = scenario_rig(directory.name, self.timeline)
        self.fault = None
        self.rig.counters = Mock(return_value={})
        self.rig.clock = Mock(side_effect=self.read_clock)
        self.rig.source.configure.side_effect = self.configure_source

    def read_clock(self):
        utc = self.clock.time()
        return dict(
            query_start_utc=utc,
            query_end_utc=utc,
            utc_seconds=utc + (7200 if self.fault == "clockJump" else 0),
        )

    def configure_source(self, options=None, **settings):
        cursor = self.timeline.cursor()
        if self.fault != "missingSend":
            self.timeline.events.append(
                dict(
                    sequence=1 if self.fault == "staleEvent" else 11,
                    kind="scheduled"
                    if self.fault == "scheduledOnly"
                    else "broadcast"
                    if settings.get("broadcast_enabled")
                    else "reply",
                    monotonic=self.clock.monotonic() + 0.1,
                    length=1 if self.fault == "nonempty" else 0,
                    raw_hex="00" if self.fault == "nonempty" else "",
                )
            )
        return cursor

    def test_empty_packets_require_actual_sends_in_each_mode(self):
        """单播与广播均须有本轮真实空包，不能以时钟不变代替注入。"""
        for mode in ("unicast", "broadcast"):
            with self.subTest(mode=mode):
                self.timeline.events.clear()
                self.rig.run_scenario("TC-07", f"{mode}:length:0:on")
                evidence = self.rig.recorder.call_args.args[0]
                self.assertTrue(evidence["clock_unchanged"])
                self.assertEqual(len(evidence["sent_events"]), 1)
                self.assertEqual(evidence["sent_events"][0]["raw_hex"], "")

    def test_missing_or_invalid_empty_packet_traffic_cannot_pass(self):
        """无发送、仅调度、历史记录和非空负载分别保护独立的证据边界。"""
        for fault in (
            "missingSend",
            "scheduledOnly",
            "staleEvent",
            "nonempty",
        ):
            with self.subTest(fault=fault):
                self.timeline.events.clear()
                self.fault = fault
                with self.assertRaisesRegex(AssertionError, "空.*实际发送"):
                    self.rig.run_scenario("TC-07", "unicast:length:0:on")
                self.rig.clock.assert_not_called()

    def test_clock_failure_preserves_actual_empty_packet_evidence(self):
        """注入成立后仍须检查设备跳时，失败时保留已经取得的发送证据。"""
        self.fault = "clockJump"
        with self.assertRaisesRegex(AssertionError, "设备时间跟随"):
            self.rig.run_scenario("TC-07", "broadcast:length:0:on")
        evidence = self.rig.recorder.call_args.args[0]
        self.assertEqual(len(evidence["sent_events"]), 1)
        self.assertFalse(evidence["clock_unchanged"])
