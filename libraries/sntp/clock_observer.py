"""设备时钟查询、独立时间核对及秒沿测量。"""

import time

from libraries.errors import DeviceOutputError, NotCoveredError
from libraries.sntp.checks import (
    check_clock_window,
    check_request_clock,
    require,
)
from libraries.sntp.measurement import ClockPhase, check_phase_near
from libraries.sntp.product import parse_clock


class ClockObserver:
    def __init__(self, rig):
        self.rig = rig

    def clock(self):
        rig = self.rig
        started_utc = time.time()
        started_monotonic = time.monotonic()
        output = rig.console.query("show clock")
        try:
            clock_data = parse_clock(output)
        except ValueError as error:
            raise DeviceOutputError(str(error)) from error
        clock_data.update(
            query_start_utc=started_utc,
            query_start_monotonic=started_monotonic,
            query_end_utc=time.time(),
            monotonic=time.monotonic(),
            duration_seconds=time.monotonic() - started_monotonic,
        )
        return clock_data

    def assert_clock_near_source(self, tolerance_seconds=2):
        rig = self.rig
        before_utc = rig.source.clock.now()
        clock_data = rig.clock()
        after_utc = rig.source.clock.now()
        check_clock_window(
            clock_data, before_utc, after_utc, tolerance_seconds
        )
        if rig.status()["mode"] == "unicast":
            request_events = rig.source.events_since(0, "request")
            require(
                bool(request_events), "缺少用于高分辨率时间核对的本轮请求。"
            )
            request_event = request_events[-1]
            source_offset = rig.source.clock.now() - time.time()
            check_request_clock(request_event, source_offset)
        else:
            phase = rig.measure_clock_phase()
            check_phase_near(phase, rig.reference_phase())
            clock_data["phase"] = phase
        return clock_data

    def reference_phase(self):
        rig = self.rig
        return rig.source.clock.now() - time.monotonic()

    def measure_clock_phase(self, timeout_seconds=5):
        rig = self.rig
        rig.log_stage(
            "测时",
            "连续查询设备时钟跳到下一秒的时刻，独立检查实际时间的快慢。",
        )
        measurement = ClockPhase()
        deadline = time.monotonic() + timeout_seconds
        try:
            while time.monotonic() < deadline:
                sample = rig.clock()
                if sample["duration_seconds"] > 0.25:
                    raise NotCoveredError(
                        "单次串口时钟查询超过250毫秒，无法可靠辨识小偏移。"
                    )
                measurement.add(sample)
                result = measurement.result()
                if result and result["uncertainty_seconds"] <= 0.16:
                    return result
                rig.observe(0.02)
            if measurement.transitions < 2 and measurement.sampling_gaps:
                raise NotCoveredError(
                    "主机采样存在空档，原测量上限内未取得两个连续秒沿。"
                )
            require(
                measurement.transitions >= 2,
                "未观察到设备时钟连续跳到下一秒，无法证明自然走时。",
            )
            raise NotCoveredError(
                "时钟跳秒时刻的测量不确定度超过160毫秒，不能区分0.5秒校时。"
            )
        finally:
            rig.recorder(
                dict(
                    kind="clockPhase",
                    phase=measurement.result(),
                    observations=measurement.samples,
                    sampling_gaps=measurement.sampling_gaps,
                )
            )
