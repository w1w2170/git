"""覆盖业务恢复的旧 T3 误报；与测试收尾恢复的回归检查分别保护。"""

import tempfile
import unittest
from unittest.mock import Mock

from libraries.errors import WaitTimeoutError
from protocols.sntp.clock import ReferenceClock
from protocols.sntp.packet import NtpPacket, pack_timestamp
from unit_tests.scenario_fakes import (
    EventTimeline,
    FakeClock,
    scenario_rig,
)


class ScenarioRecoveryTimingTests(unittest.TestCase):
    def prepare_recovery(self, case_id, fault=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        clock = FakeClock()
        clock.install(self, "libraries.sntp.rig")
        timeline = EventTimeline(clock)
        rig = scenario_rig(directory.name, timeline)
        rig.source.clock = ReferenceClock(time_source=clock)
        state = dict(responding=False, synchronized_at=None)

        def append_request(delay, offset):
            timeline.events.append(
                dict(
                    sequence=11 + len(timeline.events),
                    kind="request",
                    monotonic=clock.monotonic() + delay,
                    utc=clock.time() + delay,
                    raw_hex=NtpPacket(
                        mode=3,
                        transmit=pack_timestamp(clock.time() + delay + offset),
                    )
                    .encode()
                    .hex(),
                )
            )

        def configure_source(options=None, **settings):
            cursor = timeline.cursor()
            state["responding"] = settings.get("reply_enabled", True)
            if not state["responding"]:
                if case_id == "TC-04":
                    for delay in (1, 2, 3):
                        append_request(delay, 0)
                return cursor
            state["synchronized_at"] = clock.monotonic()
            offset = rig.source.clock.now() - clock.time()
            # 首份应答已校准 CLI 时钟，其请求仍携带校时前的 T3。
            append_request(0, offset if fault == "missingRequest" else 0)
            if fault != "missingRequest":
                append_request(1, 0 if fault == "wrongT3" else offset)
            return cursor

        def status(timeout_seconds=None):
            return dict(
                mode="unicast",
                state="sync"
                if state["responding"]
                else "init"
                if case_id == "TC-04"
                else "freerun",
                reason="timeout",
                time_source="sntp" if state["responding"] else "local",
                alarms=("N", "N", "N")
                if state["responding"]
                else ("Y", "Y", "N"),
            )

        rig.source.configure.side_effect = configure_source
        rig.status = Mock(side_effect=status)
        rig.clock = Mock(
            side_effect=lambda: dict(
                utc_seconds=clock.time()
                if fault == "wrongCliClock"
                else rig.source.clock.now()
            )
        )
        return rig, clock, state

    def test_recovery_waits_for_post_sync_request_before_checking_t3(self):
        """首次同步与断源恢复各走真实等待和测时，旧 T3 不得误报失败。"""
        for case_id, variant in (("TC-04", "init"), ("TC-10", "unicast:3590")):
            with self.subTest(case_id=case_id):
                rig, clock, state = self.prepare_recovery(case_id)
                rig.run_scenario(case_id, variant)
                self.assertGreaterEqual(
                    clock.monotonic() - state["synchronized_at"], 1
                )

    def test_recovery_rejects_missing_requests_or_uncorrected_clocks(self):
        """历史正确 T3 不能替代新请求；新 T3 和 CLI 时钟仍须各自校准。"""
        for case_id, variant in (("TC-04", "init"), ("TC-10", "unicast:3590")):
            for fault, error_type, message in (
                ("missingRequest", WaitTimeoutError, "新单播请求"),
                ("wrongT3", AssertionError, "T3"),
                ("wrongCliClock", AssertionError, "设备时钟未跟随"),
            ):
                with self.subTest(case_id=case_id, fault=fault):
                    rig, _, _ = self.prepare_recovery(case_id, fault)
                    with self.assertRaisesRegex(error_type, message):
                        rig.run_scenario(case_id, variant)
