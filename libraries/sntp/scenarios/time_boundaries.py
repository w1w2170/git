"""日期跨界、协议纪元回绕及闰秒窗口场景。"""

from datetime import datetime, timezone

from libraries.sntp.checks import require
from libraries.sntp.product import device_clock_command
from libraries.sntp.scenarios.leaps import run_leap_window
from libraries.sntp.scenarios.raw_boundaries import (
    run_era_fraction,
    run_overflow_source,
)
from libraries.sntp.scenarios.variants import validate_variant
from protocols.sntp.packet import (
    NtpPacket,
    unpack_timestamp,
)


def rollover_synchronization(rig, mode, boundary_name, phase, boundary_utc):
    """确认本阶段实际新发送、同步状态和时钟，接收计数只作诊断。"""
    before_rx = rig.counters()["SntpPktClientResponseRx"]
    cursor = rig.source.cursor()
    event_kind = "reply" if mode == "unicast" else "broadcast"
    phase_name = "边界前" if phase == "before" else "边界后"

    def received_samples(remaining_seconds):
        events = rig.source.events_since(cursor, event_kind)
        if len(events) >= 2:
            return events
        return None

    events = rig.wait(
        received_samples, 8, f"{phase_name}至少两份新校时报文实际发送"
    )
    sample_times = [
        unpack_timestamp(
            NtpPacket.decode(bytes.fromhex(event["raw_hex"])).transmit,
            boundary_utc,
        )
        for event in events
    ]
    require(
        all(
            value is not None
            and (
                value < boundary_utc
                if phase == "before"
                else value >= boundary_utc
            )
            for value in sample_times
        ),
        f"{phase_name}校时证据包含另一侧或无效的时间戳。",
    )
    rig.wait_state(
        dict(
            state="sync",
            time_source="sntp",
            alarms=("N", "N", "N"),
            operation_status="local system clock synchronized",
        ),
        8,
    )
    status_data = rig.accepted_offset(0)
    clock_data = rig.assert_clock_near_source(tolerance_seconds=0.5)
    rig.recorder(
        dict(
            kind="timeBoundarySync",
            boundary=boundary_name,
            phase=phase,
            mode=mode,
            packet_count=len(events),
            sample_utc=sample_times,
            before_rx=before_rx,
            after_rx=rig.counters()["SntpPktClientResponseRx"],
            status=status_data,
            clock=clock_data,
        )
    )
    return clock_data


def date_rollover(rig, mode, boundary_name, boundary_utc):
    rig.log_stage(
        "触发",
        "从UTC日期边界前15秒启动参考源，将设备日期故意设慢5秒；"
        "设备日期按北京时间写入。",
    )
    target_utc = boundary_utc - 15
    rig.source.configure(reply_enabled=False)
    rig.configure(["no sntp client enable", "sntp server disable"])
    rig.clock_touched = True
    rig.console.execution_view()
    rig.source.clock.set_target(target_utc)
    # 设备故意慢五秒，首次校时必须真正纠正偏差。
    rig.console.execute(device_clock_command(target_utc - 5))
    rig.resume(mode)
    rig.initial_client(mode)
    observations = []
    try:
        before_clock = rig.rollover_synchronization(
            mode, boundary_name, "before", boundary_utc
        )
        observations.append(before_clock)
        require(
            before_clock["utc_seconds"] < boundary_utc
            and rig.source.clock.now() < boundary_utc,
            "未在目标边界前完成首次 SNTP 校时，无法验证跨界全过程。",
        )
        rig.log_stage(
            "观察", "跨越UTC日期边界，连续记录设备时钟并核对前后校时证据。"
        )
        observations.extend(
            rig.observe(
                boundary_utc + 2 - rig.source.clock.now(), rig.clock, 0.2
            )
        )
        require(
            any(
                entry["utc_seconds"] >= boundary_utc for entry in observations
            ),
            "设备时间未跨过目标边界。",
        )
        # 在边界后再制造小偏差，确认报文仍参与校时且偏差能够收敛。
        rig.log_stage(
            "触发", "边界后将当前时间源前移0.5秒，检查实际校时及偏差缩小。"
        )
        rig.source.clock.shift(0.5)
        rig.accepted_offset(0.5)
        after_clock = rig.rollover_synchronization(
            mode, boundary_name, "after", boundary_utc
        )
        observations.append(after_clock)
        require(
            after_clock["utc_seconds"] > boundary_utc + 1,
            "边界后未继续推进设备时间。",
        )
        require(
            all(
                abs(
                    (right["utc_seconds"] - left["utc_seconds"])
                    - (right["monotonic"] - left["monotonic"])
                )
                < 2
                for left, right in zip(observations, observations[1:])
            ),
            "跨边界出现溢出或异常回退。",
        )
    finally:
        rig.recorder(
            dict(
                kind="timeBoundaryTrace",
                boundary=boundary_name,
                observations=observations,
            )
        )


def run_time_boundaries(rig, variant):
    validate_variant("TC-16", variant)
    mode, boundary_name = variant.split(":")
    if boundary_name == "era2036Fraction":
        return run_era_fraction(rig, mode)
    if boundary_name == "overflow2038":
        return run_overflow_source(rig, mode)
    rollover_dates = {
        "era2036": (2036, 2, 7, 6, 28, 16),
        "unix2038": (2038, 1, 19, 3, 14, 8),
    }
    if boundary_name in rollover_dates:
        boundary_utc = datetime(
            *rollover_dates[boundary_name], tzinfo=timezone.utc
        ).timestamp()
        rig.date_rollover(mode, boundary_name, boundary_utc)
        return
    run_leap_window(rig, mode, boundary_name)
