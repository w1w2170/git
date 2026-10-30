"""显式特殊时间戳和错误日期源的真机黑盒场景。"""

import time
from datetime import datetime, timezone

from libraries.sntp.checks import require
from libraries.sntp.measurement import check_phase_near
from libraries.sntp.product import device_clock_command
from protocols.sntp.packet import NtpPacket, pack_timestamp


def _prepare_date(rig, mode, target_utc):
    rig.source.configure(reply_enabled=False)
    rig.configure(["no sntp client enable", "sntp server disable"])
    rig.clock_touched = True
    rig.source.clock.set_target(target_utc)
    rig.console.execution_view()
    rig.console.execute(device_clock_command(target_utc - 5))
    rig.initial_client(mode)


def _send_single(rig, mode, transmit, receive):
    cursor = rig.source.cursor()
    sent_requests = []

    def reply_once(source, raw_request, peer, received_utc, event):
        if sent_requests:
            return
        sent_requests.append(event)
        payload = NtpPacket(
            originate=raw_request[40:48], receive=receive, transmit=transmit
        ).encode()
        source.schedule_raw(
            payload, peer, kind="rawBoundary", request_id=event["sequence"]
        )

    rig.source.configure(
        reply_enabled=mode == "unicast", request_handler=reply_once
    )
    if mode == "broadcast":
        payload = NtpPacket(
            mode=5, receive=receive, transmit=transmit
        ).encode()
        rig.source.schedule_raw(
            payload,
            (rig.settings["broadcast_address"], 123),
            kind="rawBoundary",
        )
    events = rig.wait(
        lambda remaining: rig.source.events_since(cursor, "rawBoundary"),
        6,
        "显式时间戳报文实际发送",
    )
    require(
        NtpPacket.decode(bytes.fromhex(events[0]["raw_hex"])).transmit
        == transmit,
        "实际报文未保留指定的原始八字节时间戳。",
    )
    return events[0]


def run_era_fraction(rig, mode):
    boundary = datetime(2036, 2, 7, 6, 28, 16, tzinfo=timezone.utc).timestamp()
    valid_utc = boundary + 0.5
    timestamp = bytes.fromhex("0000000080000000")
    require(
        pack_timestamp(valid_utc) == timestamp, "2036 特殊时间戳构造错误。"
    )
    evidence = dict(kind="eraFraction", mode=mode)
    try:
        _prepare_date(rig, mode, valid_utc)
        event = _send_single(rig, mode, timestamp, timestamp)
        evidence["valid_event"] = event
        evidence["valid_state"] = rig.wait_state(
            dict(alarms=("N", "N", "N")), 3
        )
        expected_phase = valid_utc - event["monotonic"]
        evidence["expected_phase"] = expected_phase
        evidence["valid_phase"] = rig.measure_clock_phase()
        check_phase_near(evidence["valid_phase"], expected_phase)
        # 先证明特殊包本身已校时，再给出同一时间轨迹的正常后续样本。
        rig.source.clock.set_target(expected_phase + time.monotonic())
        rig.resume(mode)
        rig.samples(2, timeout_seconds=8)
        evidence["synchronized_state"] = rig.wait_state(
            dict(state="sync", alarms=("N", "N", "N")), 8
        )
        evidence["synchronized_clock"] = rig.assert_clock_near_source()
        evidence["zero_event"] = _send_single(rig, mode, bytes(8), timestamp)
        rig.wait_state(dict(state="freerun", reason="source error"), 2)
        evidence["zero_phase"] = rig.measure_clock_phase()
        check_phase_near(evidence["zero_phase"], expected_phase)
        rig.source.clock.set_target(expected_phase + time.monotonic() + 0.5)
        rig.resume(mode)
        rig.samples(2, timeout_seconds=8)
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        evidence["recovery_clock"] = rig.assert_clock_near_source()
    finally:
        rig.recorder(evidence)


def run_overflow_source(rig, mode):
    target = datetime(2038, 1, 19, 3, 14, 18, tzinfo=timezone.utc).timestamp()
    evidence = dict(kind="overflowSource", mode=mode, erroneous_unix_seconds=0)
    try:
        _prepare_date(rig, mode, target)
        rig.resume(mode)
        rig.samples(2, timeout_seconds=8)
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        evidence["control_clock"] = rig.assert_clock_near_source()
        expected_phase = rig.reference_phase()
        cursor = rig.source.cursor()
        # 模拟错误回退到 Unix 零日期；整个 NTP 纪元回绕的相同位型不可区分。
        rig.source.clock.set_target(0)
        rig.resume(mode)
        rig.samples(2, cursor, 8)
        rig.wait_state(dict(state="freerun"), 3)
        kind = "reply" if mode == "unicast" else "broadcast"
        evidence["erroneous_events"] = rig.source.events_since(cursor, kind)
        evidence["rejected_phase"] = rig.measure_clock_phase()
        check_phase_near(evidence["rejected_phase"], expected_phase)
        rig.source.clock.set_target(expected_phase + time.monotonic() + 0.5)
        rig.resume(mode)
        rig.samples(2, timeout_seconds=8)
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        evidence["recovery_clock"] = rig.assert_clock_near_source()
    finally:
        rig.recorder(evidence)
