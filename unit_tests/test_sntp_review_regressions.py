"""保护周期忽略、伪成功、小偏差误采纳和提前超时；不连接设备。"""

import json
import math
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from libraries.errors import (
    EnvironmentSetupError,
    NotCoveredError,
    WaitTimeoutError,
)
from libraries.sntp.expectations import get_sntp_expectations
from libraries.sntp.library import SntpLibrary
from libraries.sntp.measurement import (
    ClockPhase,
    check_request_intervals,
)
from libraries.sntp.scenarios import ScenarioRig, deadlines
from libraries.sntp.settings import validate_settings
from protocols.sntp.clock import ReferenceClock
from protocols.sntp.packet import NtpPacket, pack_timestamp, unpack_timestamp
from protocols.sntp.server import PacketOptions
from unit_tests.scenario_fakes import FakeClock
from unit_tests.test_switch_models import SITE_SETTINGS


class CalibrationFixture:
    """模拟实际设备时钟与显示字段分离，允许注入错误采纳或忽略校时。"""

    def __init__(self, test, mode="broadcast", fault=None, compatible=False):
        self.clock = FakeClock()
        self.clock.install(
            test,
            "libraries.sntp.rig",
            "libraries.sntp.scenarios.packets",
            "libraries.sntp.scenarios.raw_boundaries",
        )
        directory = tempfile.TemporaryDirectory()
        test.addCleanup(directory.cleanup)
        self.rig = rig = ScenarioRig(SITE_SETTINGS, directory.name)
        self.mode = mode
        self.fault = fault
        self.compatible = compatible
        self.phase = self.clock.time() - self.clock.monotonic()
        self.ever_synced = True
        self.options = PacketOptions()
        self.events = []
        self.sequence = 0
        rig.source = Mock()
        rig.source.clock = ReferenceClock(time_source=self.clock)
        rig.source.cursor.side_effect = lambda: self.sequence
        rig.source.events_since.side_effect = self.events_since
        rig.source.configure.side_effect = self.configure_source
        rig.source.schedule_raw.side_effect = self.send_raw
        rig.baseline = Mock()
        rig.configure = Mock()
        rig.initial_client = Mock(side_effect=self.initialize)
        rig.samples = Mock(side_effect=self.deliver)
        rig.status = Mock(side_effect=self.status)
        rig.wait_state = Mock(side_effect=lambda *args: self.status())
        rig.accepted_offset = Mock(return_value=dict(offset_ms=500))
        rig.counters = Mock(return_value=dict(SntpPktClientResponseRx=0))
        rig.clock = Mock(side_effect=self.read_clock)
        rig.console = Mock()
        rig.console.execute.side_effect = self.set_date
        rig.expectations = get_sntp_expectations("5750A", compatible)

    def status(self, *args):
        return dict(mode=self.mode, state="sync", alarms=("N", "N", "N"))

    def initialize(self, *args):
        self.ever_synced = False

    def set_date(self, command):
        parts = command.split()
        utc = datetime(
            *(int(value) for value in parts[2:]),
            tzinfo=timezone(timedelta(hours=8)),
        ).timestamp()
        self.phase = utc - self.clock.monotonic()

    def read_clock(self):
        start = self.clock.monotonic()
        utc = math.floor(start + 0.02 + self.phase)
        self.clock.sleep(0.04)
        return dict(
            utc_seconds=utc,
            query_start_monotonic=start,
            monotonic=self.clock.monotonic(),
            duration_seconds=0.04,
        )

    def record(self, kind, payload):
        self.sequence += 1
        event = dict(
            kind=kind,
            sequence=self.sequence,
            raw_hex=payload.hex(),
            monotonic=self.clock.monotonic(),
            utc=self.clock.time(),
        )
        self.events.append(event)
        return event

    def events_since(self, cursor=0, kind=None):
        if kind == "request":
            return [
                dict(
                    raw_hex=NtpPacket(
                        mode=3,
                        transmit=pack_timestamp(
                            self.phase + self.clock.monotonic()
                        ),
                    )
                    .encode()
                    .hex(),
                    utc=self.clock.time(),
                    monotonic=self.clock.monotonic(),
                )
            ]
        return [
            event
            for event in self.events
            if event["sequence"] > cursor
            and (kind is None or event["kind"] == kind)
        ]

    def configure_source(self, options=None, **settings):
        cursor = self.sequence
        if settings.get("clock_shift_seconds") is not None:
            self.rig.source.clock.shift(settings["clock_shift_seconds"])
        self.options = options or PacketOptions()
        handler = settings.get("request_handler")
        if handler and settings.get("reply_enabled", True):
            raw = NtpPacket(
                mode=3,
                transmit=pack_timestamp(self.phase + self.clock.monotonic()),
            ).encode()
            event = self.record("request", raw)
            handler(
                self.rig.source,
                raw,
                ("192.168.2.254", 123),
                self.rig.source.clock.now(),
                event,
            )
        return cursor

    def deliver(self, count, *args, **kwargs):
        options = self.options
        accepted = options.length <= 512 or self.fault == "acceptOversized"
        if options.originate_mode != "echo" and not self.compatible:
            accepted = self.fault == "acceptMismatched"
        if self.fault == "ignoreCalibration":
            accepted = False
        if (
            self.fault == "ignoreRecovery"
            and options.length == 48
            and any(
                len(bytes.fromhex(event["raw_hex"])) > 512
                for event in self.events
            )
        ):
            accepted = False
        target_phase = self.rig.reference_phase()
        if self.ever_synced and abs(target_phase - self.phase) >= 1:
            accepted = False
        if accepted:
            self.phase = target_phase
            self.ever_synced = True
        for _ in range(count):
            raw = NtpPacket(
                mode=5 if self.mode == "broadcast" else 4,
                transmit=pack_timestamp(self.rig.source.clock.now()),
            ).encode(options.length)
            self.record(
                "broadcast" if self.mode == "broadcast" else "reply", raw
            )

    def send_raw(
        self, payload, peer, delay_seconds=0, kind="injected", request_id=None
    ):
        self.clock.sleep(delay_seconds)
        packet = NtpPacket.decode(payload)
        event = self.record(kind, payload)
        if packet.transmit == bytes(8):
            if self.fault == "acceptZero":
                self.phase -= 0.5
        elif self.fault != "rejectFraction":
            utc = unpack_timestamp(
                packet.transmit, self.rig.source.clock.now()
            )
            self.phase = utc - event["monotonic"]
            self.ever_synced = True


class EraFractionFixture(CalibrationFixture):
    """首次特殊包可调整时钟但保持init，后续正常样本才完成同步。"""

    def __init__(self, test, mode, fault=None):
        super().__init__(test, mode, fault)
        self.state = "sync"
        self.reason = None
        self.delayed_first_sample = False
        self.sample_phase_errors = []
        del self.rig.wait_state

    def initialize(self, *args):
        super().initialize(*args)
        self.state = "init"

    def status(self, *args):
        return dict(
            mode=self.mode,
            state=self.state,
            reason=self.reason,
            alarms=("Y", "Y", "N") if self.reason else ("N", "N", "N"),
        )

    def configure_source(self, options=None, **settings):
        if settings.get("request_handler") and not self.delayed_first_sample:
            # 请求或广播触发晚于参考源设置，重现真机中单包的时间锚点偏差。
            self.clock.sleep(4)
            self.delayed_first_sample = True
        super().configure_source(options, **settings)

    def send_raw(self, payload, *args, **kwargs):
        packet = NtpPacket.decode(payload)
        if packet.transmit == bytes(8):
            if self.state != "sync":
                raise AssertionError("全零负例必须在正常样本建立同步后执行。")
            self.state = "freerun"
            self.reason = "source error"
        super().send_raw(payload, *args, **kwargs)

    def deliver(self, count, *args, **kwargs):
        phase_error = self.rig.reference_phase() - self.phase
        self.sample_phase_errors.append(phase_error)
        super().deliver(count, *args, **kwargs)
        if abs(phase_error) < 1 and self.fault != "neverSync":
            self.state = "sync"
            self.reason = None


class LeapFixture(CalibrationFixture):
    """事件作用于设备时钟；虚假的LI显示不能代替实际闰秒效果。"""

    def __init__(self, test, mode, fault=None):
        super().__init__(test, mode, fault)
        self.pending = None
        self.rig.configure.side_effect = self.configure_device

    def configure_device(self, commands, expected=None):
        if "no sntp client enable" in commands:
            if self.fault != "ignoreCancellation":
                self.pending = None

    def configure_source(self, options=None, **settings):
        cursor = super().configure_source(options, **settings)
        if options is None:
            return cursor
        if options.zero_transmit and self.fault != "ignoreCancellation":
            self.pending = None
        now = self.rig.source.clock.now()
        raw = NtpPacket(
            mode=5 if self.mode == "broadcast" else 4,
            li=options.li,
            transmit=bytes(8)
            if options.zero_transmit
            else pack_timestamp(now),
        ).encode()
        if self.fault != "scheduledOnly":
            self.record(
                "broadcast" if self.mode == "broadcast" else "reply", raw
            )
        boundary = (math.floor(now / 86400) + 1) * 86400
        if options.li in (1, 2) and boundary - 3 <= now < boundary:
            if self.fault != "neverRegister":
                self.pending = (boundary, -1 if options.li == 1 else 1)
        return cursor

    def read_clock(self):
        if self.pending and self.rig.source.clock.now() >= self.pending[0]:
            self.phase += self.pending[1] * (
                2 if self.fault == "doubleLeap" else 1
            )
            self.pending = None
        return super().read_clock()


class TransitionFixture(CalibrationFixture):
    def __init__(self, test, fault=None):
        super().__init__(test, "unicast", fault)
        self.clock.install(test, "libraries.sntp.scenarios.synchronization")
        clock_patch = patch(
            "libraries.sntp.scenarios.synchronization.ReferenceClock",
            side_effect=lambda: ReferenceClock(time_source=self.clock),
        )
        clock_patch.start()
        test.addCleanup(clock_patch.stop)
        self.active = self.rig.source
        self.source_events = {id(self.rig.source): self.events}
        self.rig.source.reply.side_effect = self.old_reply
        self.rig.configure.side_effect = self.configure_device
        self.rig.auxiliary_source = Mock(side_effect=self.new_source)

    def events_since(self, cursor=0, kind=None):
        return [
            event
            for event in self.events
            if event["sequence"] > cursor
            and (kind is None or event["kind"] == kind)
        ]

    def emit_good(self, source):
        if self.fault != "ignoreNew":
            self.phase = source.clock.now() - self.clock.monotonic()
        kind = "reply" if self.mode == "unicast" else "broadcast"
        for index in range(7 if self.mode == "unicast" else 3):
            self.clock.sleep(1)
            self.sequence += 1
            packet = NtpPacket(
                mode=3 if self.mode == "unicast" else 5,
                transmit=pack_timestamp(self.phase + self.clock.monotonic()),
            ).encode()
            event = dict(
                sequence=self.sequence,
                kind="request" if self.mode == "unicast" else kind,
                monotonic=self.clock.monotonic(),
                utc=self.clock.time(),
                raw_hex=packet.hex(),
            )
            self.source_events[id(source)].append(event)
            if self.mode == "unicast":
                self.sequence += 1
                self.source_events[id(source)].append(
                    dict(event, sequence=self.sequence, kind="reply")
                )

    def configure_source(self, options=None, **settings):
        super().configure_source(options, **settings)
        if settings.get("request_handler"):
            return
        if self.active is self.rig.source:
            if settings.get("broadcast_enabled") and self.mode == "broadcast":
                self.emit_good(self.rig.source)

    def configure_device(self, commands, expected=None):
        for command in commands:
            if command.endswith("mode broadcast"):
                self.mode = "broadcast"
            elif command.endswith("mode unicast"):
                self.mode = "unicast"
                self.emit_good(self.rig.source)
            elif command.endswith(self.rig.settings["secondary_source_ip"]):
                self.active = self.secondary
            elif command.endswith(self.rig.settings["source_ip"]):
                self.active = self.rig.source
                self.emit_good(self.rig.source)

    def new_source(self, bind_ip, port, clock):
        source = self.secondary = Mock()
        source.clock = clock
        self.source_events[id(source)] = []
        source.cursor.side_effect = lambda: self.sequence
        source.events_since.side_effect = lambda cursor=0, kind=None: [
            event
            for event in self.source_events[id(source)]
            if event["sequence"] > cursor
            and (kind is None or event["kind"] == kind)
        ]
        source.configure.side_effect = lambda **settings: (
            self.emit_good(source) if settings.get("reply_enabled") else None
        )
        return source

    def old_reply(
        self, raw_request, peer, received_utc, options, request_id, clock
    ):
        self.clock.sleep(options.delay_seconds)
        if self.fault == "missingOld":
            return
        if self.fault == "acceptOld":
            self.phase = clock.now() - self.clock.monotonic()
        event = self.record(
            "reply",
            NtpPacket(
                originate=raw_request[40:48],
                receive=pack_timestamp(received_utc),
                transmit=pack_timestamp(clock.now()),
            ).encode(),
        )
        event["request_id"] = request_id


class ReviewRegressionTests(unittest.TestCase):
    def test_clock_phase_distinguishes_ignored_half_second_and_fake_offset(
        self,
    ):
        """不采纳0.5秒或只伪造偏差字段时须失败，独立时钟不能被状态代替。"""
        for fault in (None, "ignoreCalibration"):
            with self.subTest(fault=fault):
                fixture = CalibrationFixture(self, fault=fault)
                fixture.rig.source.clock.shift(0.5)
                fixture.deliver(2)
                if fault:
                    with self.assertRaisesRegex(AssertionError, "相位"):
                        fixture.rig.assert_clock_near_source(0.5)
                else:
                    fixture.rig.assert_clock_near_source(0.5)

    def test_oversized_acceptance_cannot_hide_behind_large_offset_protection(
        self,
    ):
        """超长包即使只携带小偏差也不能被采纳，避免大偏差保护掩盖误接收。"""
        for mode in ("unicast", "broadcast"):
            for fault in (
                None,
                "acceptOversized",
                "ignoreCalibration",
                "ignoreRecovery",
            ):
                with self.subTest(mode=mode, fault=fault):
                    fixture = CalibrationFixture(self, mode, fault)
                    if fault:
                        with self.assertRaises(AssertionError):
                            fixture.rig.run_scenario(
                                "TC-07", f"{mode}:length:513:on"
                            )
                    else:
                        fixture.rig.run_scenario(
                            "TC-07", f"{mode}:length:513:on"
                        )
                    events = (
                        fixture.rig.recorder.output_root / "sntp.jsonl"
                    ).read_text(encoding="utf-8")
                    evidence = next(
                        event
                        for line in events.splitlines()
                        if (event := json.loads(line))["kind"]
                        == "oversizedPacket"
                    )
                    outcomes = {
                        name: check["outcome"]
                        for name, check in evidence["checks"].items()
                    }
                    self.assertEqual(
                        outcomes,
                        dict(
                            accept512="failed"
                            if fault == "ignoreCalibration"
                            else "passed",
                            rejectOversized="failed"
                            if fault == "acceptOversized"
                            else "notRun"
                            if fault == "ignoreCalibration"
                            else "passed",
                            recovery="failed"
                            if fault == "ignoreRecovery"
                            else "notRun"
                            if fault
                            else "passed",
                        ),
                    )

    def test_length_control_requires_sntp_source_before_oversized_injection(
        self,
    ):
        """合并后不能只检查sync而漏掉来源；原超长包测试未保护该断言。"""
        for mode in ("unicast", "broadcast"):
            with self.subTest(mode=mode):
                fixture = CalibrationFixture(self, mode)
                rig = fixture.rig
                rig.status = Mock(
                    return_value=dict(
                        mode=mode,
                        state="sync",
                        time_source="local",
                        alarms=("N", "N", "N"),
                    )
                )
                rig.wait_state = ScenarioRig.wait_state.__get__(rig)
                with self.assertRaises(WaitTimeoutError):
                    rig.run_scenario("TC-07", f"{mode}:length:513:on")
                self.assertEqual(fixture.options.length, 512)

    def test_originate_configuration_changes_expected_business_result(self):
        """请求回显不匹配时按配置检查接受或拒绝，不能忽略所选产品预期。"""
        for compatible in (False, True):
            for path in ("zero", "mismatch"):
                with self.subTest(compatible=compatible, path=path):
                    fixture = CalibrationFixture(
                        self, "unicast", compatible=compatible
                    )
                    fixture.rig.run_scenario("TC-11", path)
                    self.assertAlmostEqual(
                        fixture.phase, fixture.rig.reference_phase()
                    )
        fixture = CalibrationFixture(self, "unicast", "acceptMismatched")
        with self.assertRaisesRegex(AssertionError, "相位"):
            fixture.rig.run_scenario("TC-11", "mismatch")

    def test_unknown_originate_policy_is_uncovered_instead_of_guessed(self):
        """产品兼容预期未知时必须未覆盖，不能猜测接受或拒绝。"""
        fixture = CalibrationFixture(self, "unicast")
        fixture.rig.expectations = get_sntp_expectations("unknown-model")
        with self.assertRaises(NotCoveredError):
            fixture.rig.run_scenario("TC-11", "zero")

    def test_overflow_source_is_rejected_and_correct_source_recovers(self):
        """2038年同步后拒绝错误1970年参考，正确日期恢复后仍须实际校时。"""
        for mode in ("unicast", "broadcast"):
            fixture = CalibrationFixture(self, mode)
            fixture.rig.run_scenario("TC-16", f"{mode}:overflow2038")

    def test_switching_cannot_hide_old_packet_adoption_or_ignore_new_source(
        self,
    ):
        """先单独检查旧应答，再检查新源，防止新源立即纠正掩盖旧时间被采纳。"""
        for target in ("mode", "source"):
            for fault in (None, "acceptOld", "ignoreNew", "missingOld"):
                with self.subTest(target=target, fault=fault):
                    fixture = TransitionFixture(self, fault)
                    if fault:
                        with self.assertRaises(AssertionError):
                            fixture.rig.run_scenario("TC-14", target)
                    else:
                        fixture.rig.run_scenario("TC-14", target)

    def test_raw_2036_fraction_is_actually_used_and_zero_is_not(self):
        """秒字段为零而小数非零的报文须真正校时，完整全零时间戳不能校时。"""
        for mode in ("unicast", "broadcast"):
            for fault in (None, "rejectFraction", "acceptZero"):
                with self.subTest(mode=mode, fault=fault):
                    fixture = EraFractionFixture(self, mode, fault)
                    if fault:
                        with self.assertRaisesRegex(
                            AssertionError, "时钟相位"
                        ):
                            fixture.rig.run_scenario(
                                "TC-16", f"{mode}:era2036Fraction"
                            )
                        if fault == "rejectFraction":
                            fixture.rig.samples.assert_not_called()
                    else:
                        fixture.rig.run_scenario(
                            "TC-16", f"{mode}:era2036Fraction"
                        )
                        self.assertEqual(
                            NtpPacket.decode(
                                bytes.fromhex(fixture.events[0]["raw_hex"])
                            ).mode,
                            3 if mode == "unicast" else 5,
                        )
                        self.assertAlmostEqual(
                            fixture.sample_phase_errors[0], 0, places=6
                        )

    def test_raw_2036_fraction_still_requires_later_stable_sync(self):
        """特殊报文本身校时后，后续正常报文仍须建立稳定同步。"""
        for mode in ("unicast", "broadcast"):
            with self.subTest(mode=mode):
                fixture = EraFractionFixture(self, mode, "neverSync")
                with self.assertRaisesRegex(AssertionError, "等待超时"):
                    fixture.rig.run_scenario(
                        "TC-16", f"{mode}:era2036Fraction"
                    )
                fixture.rig.samples.assert_called_once()
                self.assertFalse(
                    any(
                        event["kind"] == "rawBoundary"
                        and NtpPacket.decode(
                            bytes.fromhex(event["raw_hex"])
                        ).transmit
                        == bytes(8)
                        for event in fixture.events
                    )
                )

    def test_model_defaults_override_and_invalid_setting(self):
        for model in ("5750a", "5750c", "5752a", "5752b", "5752c"):
            self.assertTrue(
                get_sntp_expectations(model)["originate_compatible"]
            )
        self.assertFalse(
            get_sntp_expectations("5745a")["originate_compatible"]
        )
        self.assertFalse(
            get_sntp_expectations("5750a", False)["originate_compatible"]
        )
        self.assertTrue(
            get_sntp_expectations("unknown", True)["originate_compatible"]
        )
        for invalid in ("False", 0, 1):
            with self.assertRaises(EnvironmentSetupError):
                validate_settings(
                    dict(SITE_SETTINGS, originate_compatible=invalid)
                )

    def test_robot_serialized_false_remains_strict_and_invalid_value_fails(
        self,
    ):
        library = SntpLibrary()
        for value, expected in (
            ("False", False),
            ("True", True),
            ("None", None),
        ):
            library.variable = Mock(return_value=value)
            self.assertIs(library.originate_policy(), expected)
        library.variable = Mock(return_value="unexpected")
        with self.assertRaises(EnvironmentSetupError):
            library.originate_policy()

    def test_period_matrix_rejects_fixed_and_unrestored_periods(self):
        """忽略周期修改或从5秒无法改回1秒时须失败，不能只看配置显示。"""
        for actual in ((1, 5, 1), (2, 2, 2), (1, 1, 1), (1, 5, 5), (1, 5, 2)):
            with self.subTest(actual=actual):

                def check():
                    for expected, interval in zip((1, 5, 1), actual):
                        check_request_intervals(
                            [
                                dict(monotonic=index * interval)
                                for index in range(6)
                            ],
                            expected,
                        )

                if actual == (1, 5, 1):
                    check()
                else:
                    with self.assertRaises(AssertionError):
                        check()

    def test_phase_rejects_intermediate_jump_and_slow_measurement(self):
        """中途跳时应失败；查询过慢不足以区分小偏差时不能误报通过。"""
        phase = ClockPhase()
        phase.add(
            dict(utc_seconds=100, monotonic=10, query_start_monotonic=9.9)
        )
        with self.assertRaisesRegex(AssertionError, "跳变"):
            phase.add(
                dict(utc_seconds=103, monotonic=10.1, query_start_monotonic=10)
            )
        fixture = CalibrationFixture(self)
        fixture.rig.clock.return_value = None
        fixture.rig.clock.side_effect = lambda: dict(duration_seconds=0.5)
        with self.assertRaises(NotCoveredError):
            fixture.rig.measure_clock_phase()


class DeadlineRegressionTests(unittest.TestCase):
    def test_poll_one_measures_both_early_and_late_expiry(self):
        """Poll=1不仅显示6秒，还须拒绝过早及过晚的实际断源超时。"""
        for actual_threshold in (3, 6, 20):
            with self.subTest(actual_threshold=actual_threshold):
                clock = FakeClock(10)
                clock.install(self, "libraries.sntp.scenarios.deadlines")
                rig = Mock()
                event = dict(
                    monotonic=10,
                    raw_hex=NtpPacket(mode=5, poll=1).encode().hex(),
                )
                rig.source.events_since.return_value = [event]
                rig.observe.side_effect = clock.sleep
                rig.status.side_effect = lambda: dict(
                    state="sync"
                    if clock.monotonic() < 10 + actual_threshold
                    else "freerun",
                    reason="timeout",
                )
                if actual_threshold == 6:
                    deadlines.broadcast_timeout(rig, 1)
                else:
                    with self.assertRaises(AssertionError):
                        deadlines.broadcast_timeout(rig, 1)

    def test_unicast_waits_for_third_round_and_its_receive_deadline(self):
        """必须等第三轮请求的接收等待结束，不能提前把三次发送当三轮失败。"""
        for failures, expired_at in ((2, 11), (3, 8.5), (3, 11)):
            with self.subTest(failures=failures, expired_at=expired_at):
                clock = FakeClock(0)
                clock.install(self, "libraries.sntp.scenarios.deadlines")
                rig = Mock()
                rig.observe.side_effect = clock.sleep
                rig.status.side_effect = lambda: dict(
                    state="sync"
                    if clock.monotonic() < expired_at
                    else "freerun",
                    reason="timeout",
                    alarms=("Y", "Y", "N"),
                    time_source="local",
                    operation_status="server 1 not responding",
                )
                requests = [
                    dict(monotonic=value) for value in (0, 4, 8)[:failures]
                ]
                if failures == 3 and expired_at == 11:
                    deadlines.unicast_timeout(rig, requests)
                else:
                    with self.assertRaises(AssertionError):
                        deadlines.unicast_timeout(rig, requests)


class LeapRegressionTests(unittest.TestCase):
    def test_leaps_and_cancellation_require_actual_clock_effect(
        self,
    ):
        """闰秒生效与取消均按设备时间变化判定，不能以通知已发送代替。"""
        for mode in ("unicast", "broadcast"):
            for boundary in (
                "positiveLeap",
                "negativeLeap",
                "outsidePlus",
                "outsideMinus",
                "clearInvalid",
                "clearDisabled",
            ):
                with self.subTest(mode=mode, boundary=boundary):
                    fixture = LeapFixture(self, mode)
                    fixture.rig.run_scenario("TC-16", f"{mode}:{boundary}")

    def test_never_registered_event_cannot_pass_cancellation(self):
        """取消前须先证明同条件闰秒确实生效，避免从未生效却宣称取消成功。"""
        for boundary in ("clearInvalid", "clearDisabled"):
            fixture = LeapFixture(self, "broadcast", "neverRegister")
            with self.assertRaises(AssertionError):
                fixture.rig.run_scenario("TC-16", f"broadcast:{boundary}")

    def test_ignored_cancellation_double_event_and_scheduled_only_cannot_pass(
        self,
    ):
        """取消未生效、重复调钟或只有调度无实际发送都不能通过。"""
        for boundary, fault in (
            ("clearInvalid", "ignoreCancellation"),
            ("clearDisabled", "ignoreCancellation"),
            ("positiveLeap", "doubleLeap"),
            ("positiveLeap", "scheduledOnly"),
        ):
            with self.subTest(boundary=boundary, fault=fault):
                fixture = LeapFixture(self, "broadcast", fault)
                with self.assertRaises(AssertionError):
                    fixture.rig.run_scenario("TC-16", f"broadcast:{boundary}")
