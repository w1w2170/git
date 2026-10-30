"""以同条件正对照、窗口内通知及独立秒沿测量验证闰秒。"""

from datetime import datetime, timezone

from libraries.errors import NotCoveredError
from libraries.sntp.checks import require
from libraries.sntp.measurement import check_phase_shift
from libraries.sntp.product import device_clock_command
from protocols.sntp.packet import NtpPacket, unpack_timestamp
from protocols.sntp.server import PacketOptions


def run_leap_window(rig, mode, boundary_name):
    control = None
    if boundary_name.startswith("clear"):
        control = _execute_window(rig, mode, "positiveLeap")
    return _execute_window(rig, mode, boundary_name, control)


def _execute_window(rig, mode, boundary_name, control=None):
    outside = boundary_name.startswith("outside")
    negative = boundary_name in ("negativeLeap", "outsideMinus")
    li_value = 2 if negative else 1
    date_parts = (
        (2030, 5, 1, 12, 0, 0)
        if outside
        else (2030, 12, 31, 23, 59, 40)
        if negative
        else (2030, 6, 30, 23, 59, 40)
    )
    target = datetime(*date_parts, tzinfo=timezone.utc).timestamp()
    boundary = target + 20
    evidence = dict(
        kind="leapWindow",
        mode=mode,
        boundary=boundary_name,
        control=control,
        observations=[],
    )
    rig.source.configure(reply_enabled=False)
    rig.configure(["no sntp client enable", "sntp server disable"])
    rig.clock_touched = True
    try:
        rig.source.clock.set_target(target)
        rig.console.execution_view()
        rig.console.execute(device_clock_command(target))
        rig.resume(mode)
        rig.initial_client(mode)
        rig.samples(2, timeout_seconds=8)
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        evidence["before_phase"] = rig.measure_clock_phase()
        if not outside:
            if rig.source.clock.now() >= boundary - 4:
                raise NotCoveredError(
                    "准备过慢，未在闰秒通知窗口之前完成有效基线。"
                )
            rig.observe(max(0, boundary - 3 - rig.source.clock.now()))
        cursor = rig.resume(mode, PacketOptions(li=li_value))
        kind = "reply" if mode == "unicast" else "broadcast"
        notifications = rig.wait(
            lambda remaining: rig.source.events_since(cursor, kind),
            1.5 if not outside else 3,
            "本轮闰秒通知实际发送",
            0.05,
        )
        packet = NtpPacket.decode(bytes.fromhex(notifications[0]["raw_hex"]))
        sent_utc = unpack_timestamp(packet.transmit, target)
        require(packet.li == li_value, "实际报文不含本轮闰秒通知。")
        if not outside:
            require(
                boundary - 3 <= sent_utc < boundary - 1,
                "通知未在可验证取消动作的目标窗口内实际发送。",
            )
        evidence["notifications"] = notifications
        if boundary_name.startswith("clear"):
            require(control is not None, "取消场景缺少同条件正闰秒对照。")
            rig.observe(0.2)
            if boundary_name == "clearInvalid":
                invalid_cursor = rig.resume(
                    mode, PacketOptions(zero_transmit=True)
                )
                evidence["invalid_events"] = rig.wait(
                    lambda remaining: rig.source.events_since(
                        invalid_cursor, kind
                    ),
                    1.5,
                    "取消用无效报文实际发送",
                    0.05,
                )
                require(
                    all(
                        NtpPacket.decode(
                            bytes.fromhex(event["raw_hex"])
                        ).transmit
                        == bytes(8)
                        for event in evidence["invalid_events"]
                    ),
                    "取消流量并非零发送时间戳报文。",
                )
                rig.wait_state(dict(state="freerun", reason="source error"), 1)
            else:
                rig.configure(
                    ["no sntp client enable"], dict(client_enabled=False)
                )
            evidence["cancelled_utc"] = rig.source.clock.now()
            if evidence["cancelled_utc"] >= boundary:
                raise NotCoveredError(
                    "取消动作在事件边界后才完成，不能证明取消生效。"
                )
        duration = (
            7 if outside else max(0, boundary + 4 - rig.source.clock.now())
        )
        evidence["observations"] = rig.observe(duration, rig.clock, 0.1)
        evidence["after_phase"] = rig.measure_clock_phase()
        expected_shift = (
            0
            if outside or boundary_name.startswith("clear")
            else 1
            if negative
            else -1
        )
        check_phase_shift(
            evidence["before_phase"], evidence["after_phase"], expected_shift
        )
        evidence["expected_shift_seconds"] = expected_shift
        return evidence
    finally:
        rig.recorder(evidence)
