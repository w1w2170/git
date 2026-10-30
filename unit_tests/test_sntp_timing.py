"""保护在途报文、批次交界、慢 CLI 和主机采样空档下的业务判定。"""

import math
import tempfile
import threading
import unittest
from types import MethodType, SimpleNamespace
from unittest.mock import Mock

from libraries.errors import NotCoveredError
from libraries.sntp.expectations import get_sntp_expectations
from libraries.sntp.measurement import ClockPhase, check_phase_near
from libraries.sntp.scenarios import ScenarioRig, configuration, packets
from protocols.sntp.clock import ReferenceClock
from protocols.sntp.packet import NtpPacket, pack_timestamp, unpack_timestamp
from protocols.sntp.server import PacketOptions, SntpSource
from unit_tests.scenario_fakes import FakeClock
from unit_tests.test_sntp_review_regressions import (
    CalibrationFixture,
    LeapFixture,
)
from unit_tests.test_switch_models import SITE_SETTINGS


class ScenarioTimingTests(unittest.TestCase):
    def test_source_filter_excludes_inflight_normal_but_rejects_bad_source(
        self,
    ):
        """独立覆盖来源过滤的在途正常包，错误来源的真实增量仍须失败。"""
        for accept_wrong in (False, True):
            with self.subTest(accept_wrong=accept_wrong):
                directory = tempfile.TemporaryDirectory()
                self.addCleanup(directory.cleanup)
                clock = FakeClock()
                clock.install(
                    self,
                    "libraries.sntp.rig",
                    "libraries.sntp.scenarios.synchronization",
                )
                rig = ScenarioRig(SITE_SETTINGS, directory.name)
                rig.source = Mock()
                rig.source.configure.return_value = 20
                rig.source.clock = ReferenceClock(time_source=clock)
                rig.baseline = Mock()
                rig.wait_state = Mock()
                rig.samples = Mock()
                rig.assert_clock_near_source = Mock(return_value={})
                rig.clock = Mock(
                    side_effect=lambda: dict(
                        utc_seconds=clock.time(),
                        query_start_utc=clock.time(),
                        query_end_utc=clock.time(),
                    )
                )
                rig.recorder = Mock(
                    wraps=rig.recorder, output_root=rig.recorder.output_root
                )
                state = SimpleNamespace(rx=7005, inflight=True)

                def counters():
                    result = dict(SntpPktClientResponseRx=state.rx)
                    clock.sleep(0.125)
                    if state.inflight:
                        state.rx += 1
                        state.inflight = False
                    return result

                def wrong_source_configuration(**settings):
                    if settings.get("broadcast_enabled"):
                        if accept_wrong:
                            state.rx += 1
                        wrong_source.events_since.return_value = [
                            dict(
                                sequence=11 + index,
                                kind="broadcast",
                                monotonic=clock.monotonic() + index,
                                source=[SITE_SETTINGS["source_ip"], 124],
                                peer=[SITE_SETTINGS["broadcast_address"], 123],
                                raw_hex=NtpPacket(
                                    mode=5,
                                    transmit=pack_timestamp(
                                        rig.source.clock.now() + index
                                    ),
                                )
                                .encode()
                                .hex(),
                            )
                            for index in range(2)
                        ]
                        clock.sleep(2)
                    return 10

                wrong_source = Mock()
                wrong_source.configure.side_effect = wrong_source_configuration
                rig.auxiliary_source = Mock(return_value=wrong_source)
                rig.counters = Mock(side_effect=counters)
                if accept_wrong:
                    with self.assertRaisesRegex(AssertionError, "有效接收"):
                        rig.run_scenario("TC-05", "wrongPort")
                else:
                    rig.run_scenario("TC-05", "wrongPort")
                evidence = rig.recorder.call_args.args[0]
                self.assertEqual(evidence["before_rx"], 7006)
                self.assertEqual(evidence["after_rx"], 7006 + accept_wrong)

    def test_repeat_enable_accounts_for_cli_time_but_rejects_extra_burst(self):
        """配置占用1.2秒时允许正常五份请求，额外密集请求不能通过。"""
        for flow in ("normal", "burst", "fastCadence"):
            with self.subTest(flow=flow):
                clock = FakeClock(monotonic_seconds=0)
                clock.install(self, "libraries.sntp.scenarios.configuration")
                rig = Mock()
                rig.settings = SITE_SETTINGS
                rig.expectations = get_sntp_expectations("5750A")
                rig.counters.return_value = dict(SntpPktClientRequestTx=0)
                rig.status.return_value = dict(state="sync")

                def configure(commands, *args):
                    if commands == ["sntp client enable"] * 2:
                        clock.sleep(1.2)

                def requests(cursor, kind):
                    interval = 0.81 if flow == "fastCadence" else 1
                    times = [
                        cursor + 0.1 + index * interval for index in range(10)
                    ]
                    if flow == "burst":
                        times.append(cursor + 0.15)
                    return [
                        dict(monotonic=value)
                        for value in sorted(times)
                        if value <= clock.monotonic()
                    ]

                rig.configure.side_effect = configure
                rig.observe.side_effect = clock.sleep
                rig.source.cursor.side_effect = clock.monotonic
                rig.source.events_since.side_effect = requests
                if flow != "normal":
                    with self.assertRaisesRegex(AssertionError, "额外请求"):
                        configuration.run_configuration(rig, "configuration")
                else:
                    configuration.run_configuration(rig, "configuration")
                evidence = rig.recorder.call_args.args[0]
                self.assertAlmostEqual(evidence["window_seconds"], 4.2)
                self.assertEqual(evidence["maximum_requests"], 5)

    def test_old_512_packet_cannot_contaminate_oversized_batch(self):
        """切换前最后一份512字节报文须排除在513字节刺激证据之外。"""
        fixture = CalibrationFixture(self, "broadcast")
        fixture.rig.recorder = Mock(
            wraps=fixture.rig.recorder,
            output_root=fixture.rig.recorder.output_root,
        )
        injected = []

        def inject_old_packet(stage, message):
            if stage == "时间源" and fixture.options.length == 512:
                injected.append(True)
                fixture.record(
                    "broadcast",
                    NtpPacket(
                        mode=5,
                        transmit=pack_timestamp(
                            fixture.rig.source.clock.now()
                        ),
                    ).encode(512),
                )

        fixture.rig.log_stage = Mock(side_effect=inject_old_packet)
        fixture.rig.run_scenario("TC-07", "broadcast:length:513:on")
        self.assertTrue(injected)
        self.assertEqual(
            fixture.rig.recorder.call_args.args[0]["checks"][
                "rejectOversized"
            ]["outcome"],
            "passed",
        )

    def test_old_li_zero_packet_cannot_replace_new_leap_notification(self):
        """即使切换前恰好发出普通广播，通知检查仍须核对新批次LI。"""
        fixture = LeapFixture(self, "broadcast")
        injected = []

        def inject_old_packet(stage, message):
            now = fixture.rig.source.clock.now()
            boundary = (math.floor(now / 86400) + 1) * 86400
            if stage == "时间源" and 0 < boundary - now <= 3.1:
                injected.append(True)
                fixture.record(
                    "broadcast",
                    NtpPacket(mode=5, transmit=pack_timestamp(now)).encode(),
                )

        fixture.rig.log_stage = Mock(side_effect=inject_old_packet)
        fixture.rig.run_scenario("TC-16", "broadcast:positiveLeap")
        self.assertTrue(injected)

    def test_clock_shift_cannot_leak_into_normal_packet_options(self):
        """改变错误时间时，切换前的正常格式报文只能携带原参考时间。"""
        clock = FakeClock()
        source = SntpSource("127.0.0.1", 0, "127.0.0.1")
        source.clock = ReferenceClock(time_source=clock)
        rig = Mock()
        rig.source = source
        rig.resume = MethodType(ScenarioRig.resume, rig)
        rig.counters.return_value = {}
        rig.expectations = get_sntp_expectations("5750A")
        offsets = []

        def capture_old_packet(stage, message):
            if stage == "时间源":
                packet = NtpPacket.decode(source._packet(source.options))
                offsets.append(
                    unpack_timestamp(packet.transmit, clock.time())
                    - clock.time()
                )

        rig.log_stage.side_effect = capture_old_packet
        packets.run_invalid_packets(rig, "broadcast:version:5:on")
        self.assertEqual(offsets, [0])
        self.assertEqual(source.options.version, 5)
        self.assertEqual(source.clock.now() - clock.time(), 7200)


class SourceTransitionTests(unittest.TestCase):
    def test_clock_options_and_batch_cursor_change_under_the_send_lock(self):
        """发送线程撞上修改参考时间的中间点，也只能发出新批次的新格式。"""
        source = SntpSource("127.0.0.1", 0, broadcast_address="127.0.0.1")
        source.socket_handle = Mock()
        source.configure(reply_enabled=False, broadcast_enabled=True)
        source._send_broadcast_if_due()
        shifted = threading.Event()
        release = threading.Event()
        sent = threading.Event()
        result = []
        errors = []
        original_shift = source.clock.shift

        def shift(seconds):
            original_shift(seconds)
            shifted.set()
            if not release.wait(2):
                raise AssertionError("测试未释放参考时间切换")

        source.clock.shift = shift

        def configure():
            try:
                result.append(
                    source.configure(
                        PacketOptions(version=5),
                        reply_enabled=False,
                        broadcast_enabled=True,
                        clock_shift_seconds=7200,
                    )
                )
            except BaseException as error:
                errors.append(error)

        def send():
            source._send_broadcast_if_due()
            sent.set()

        writer = threading.Thread(target=configure)
        sender = threading.Thread(target=send)
        try:
            writer.start()
            self.assertTrue(shifted.wait(1), "未进入参考时间切换")
            sender.start()
            self.assertFalse(sent.wait(0.05), "发送穿过了尚未完成的配置切换")
        finally:
            release.set()
            writer.join(2)
            if sender.ident is not None:
                sender.join(2)
        self.assertFalse(errors, errors)
        self.assertFalse(writer.is_alive())
        self.assertFalse(sender.is_alive())
        self.assertTrue(sent.is_set())
        self.assertEqual(result, [1])
        events = source.events_since(result[0], "broadcast")
        self.assertEqual(len(events), 1)
        self.assertEqual(
            NtpPacket.decode(bytes.fromhex(events[0]["raw_hex"])).version, 5
        )


class ClockSamplingGapTests(unittest.TestCase):
    def test_normal_clock_survives_host_pause_within_original_deadline(self):
        """主机漏采两秒后重建连续秒沿，总测量仍限于原5秒。"""
        fixture = CalibrationFixture(self, "broadcast")
        fixture.rig.recorder = Mock(
            wraps=fixture.rig.recorder,
            output_root=fixture.rig.recorder.output_root,
        )
        calls = []

        def read_clock():
            if len(calls) == 1:
                fixture.clock.sleep(2)
            calls.append(True)
            return fixture.read_clock()

        fixture.rig.clock.side_effect = read_clock
        start = fixture.clock.monotonic()
        result = fixture.rig.measure_clock_phase()
        check_phase_near(result, fixture.phase)
        self.assertLess(fixture.clock.monotonic() - start, 5)
        self.assertTrue(
            fixture.rig.recorder.call_args.args[0]["sampling_gaps"]
        )

    def test_repeated_missing_samples_do_not_restart_measurement_timeout(self):
        """连续缺样只能在原截止时间内重采，不能无限延长或判为设备故障。"""
        fixture = CalibrationFixture(self, "broadcast")

        def read_clock():
            fixture.clock.sleep(0.4)
            return fixture.read_clock()

        fixture.rig.clock.side_effect = read_clock
        start = fixture.clock.monotonic()
        with self.assertRaises(NotCoveredError):
            fixture.rig.measure_clock_phase()
        self.assertLess(fixture.clock.monotonic() - start, 5.5)

    def test_host_pause_cannot_hide_a_stopped_backward_or_jumping_clock(self):
        """有采样空档也必须拒绝超出自然走时范围的停钟、回退及大跳变。"""
        for utc in (100, 99, 105):
            with self.subTest(utc=utc):
                phase = ClockPhase()
                phase.add(
                    dict(
                        utc_seconds=100,
                        query_start_monotonic=10,
                        monotonic=10.05,
                    )
                )
                with self.assertRaises(AssertionError):
                    phase.add(
                        dict(
                            utc_seconds=utc,
                            query_start_monotonic=12,
                            monotonic=12.05,
                        )
                    )

    def test_repeated_short_gaps_cannot_hide_a_frozen_clock(self):
        """累计走时也须正常，不能因每次缺样都小于一秒而掩盖停钟。"""
        phase = ClockPhase()
        phase.add(
            dict(utc_seconds=100, query_start_monotonic=10, monotonic=10.05)
        )
        with self.assertRaises(AssertionError):
            for start in (10.4, 10.8, 11.2):
                phase.add(
                    dict(
                        utc_seconds=100,
                        query_start_monotonic=start,
                        monotonic=start + 0.05,
                    )
                )

    def test_gap_keeps_existing_phase_constraints_against_small_jump(self):
        """重采不能丢弃已有相位证据，否则可能放过空档期间的小幅跳时。"""
        phase = ClockPhase()
        samples = [(100, 10), (100, 10.94), (101, 11)]
        samples.extend(
            (104, start) for start in (13.5, 13.7, 13.9, 14.1, 14.3, 14.44)
        )
        for utc, start in samples:
            phase.add(
                dict(
                    utc_seconds=utc,
                    query_start_monotonic=start,
                    monotonic=start + 0.04,
                )
            )
        with self.assertRaisesRegex(AssertionError, "自然走时"):
            phase.add(
                dict(
                    utc_seconds=105,
                    query_start_monotonic=14.5,
                    monotonic=14.54,
                )
            )
