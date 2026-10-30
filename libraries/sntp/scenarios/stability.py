"""反复启停、密集广播后的设备走时与后续校时。"""

import time

from libraries.sntp.checks import require
from libraries.sntp.scenarios.observations import (
    correlated_events,
    measure_target_clock,
    update_burst_traffic,
)
from libraries.sntp.scenarios.variants import validate_variant
from protocols.sntp.packet import (
    NtpPacket,
    pack_timestamp,
)


def _capture_burst_clock(rig, evidence, initial=False):
    clock_data = measure_target_clock(rig.clock(), evidence)
    observations = "initial_observations" if initial else "observations"
    evidence[observations].append(clock_data)
    if initial:
        return clock_data if clock_data["within_target"] else None
    require(
        clock_data["within_target"],
        "密集广播后的设备时钟偏离目标自然走时范围。",
    )
    return clock_data


def _verify_burst_followup(rig, evidence):
    synchronized = dict(
        state="sync",
        time_source="sntp",
        alarms=("N", "N", "N"),
        operation_status="local system clock synchronized",
    )
    recovery_cursor = rig.source.cursor()
    rig.log_stage(
        "后续校时", "恢复同一时间源的正常广播，验证新样本继续参与校时。"
    )
    rig.resume("broadcast")
    rig.samples(2, recovery_cursor, 8)
    evidence["normal_state"] = rig.wait_state(synchronized, 8)
    evidence["normal_clock"] = rig.assert_clock_near_source()
    followup_cursor = rig.source.cursor()
    evidence["followup_cursor"] = followup_cursor
    rig.log_stage(
        "触发",
        "将当前时间源前移0.5秒，确认设备实际校时且偏差缩小至150毫秒内。",
    )
    rig.source.clock.shift(evidence["followup_offset_seconds"])
    evidence["followup_accepted_offset"] = rig.accepted_offset(0.5)
    rig.samples(2, followup_cursor, 8)
    evidence["followup_converged_offset"] = rig.accepted_offset(0)
    evidence["followup_state"] = rig.wait_state(synchronized, 8)
    evidence["followup_clock"] = rig.assert_clock_near_source()
    evidence["recovered"] = True


def _prepare_burst(rig, direction=1):
    rig.baseline()
    rig.source.configure(reply_enabled=False, broadcast_enabled=False)
    rig.clock_touched = True
    rig.initial_client("broadcast")
    rig.source.clock.set_offset(direction * 7200)
    before_rx = rig.counters()["SntpPktClientResponseRx"]
    cursor = rig.source.cursor()
    packet_count = 40
    batch_id = f"broadcast-burst-{cursor}"
    send_at = time.monotonic() + 0.5
    target_utc = rig.source.clock.now() + 0.5
    raw_packet = NtpPacket(
        mode=5, transmit=pack_timestamp(target_utc)
    ).encode()
    evidence = dict(
        kind="broadcastBurstEvidence",
        direction=direction,
        batch_id=batch_id,
        expected_packet_count=packet_count,
        target_utc=target_utc,
        target_monotonic=send_at,
        clock_tolerance_seconds=2,
        before_rx=before_rx,
        after_rx=None,
        receive_delta=None,
        sent_packet_count=0,
        sent_sequences=[],
        initial_observations=[],
        observations=[],
        followup_offset_seconds=0.5,
        recovered=False,
    )

    return evidence, raw_packet, cursor


def _send_burst(rig, evidence, raw_packet, cursor):
    def capture_traffic():
        events = correlated_events(
            rig.source.events_since(cursor, "burst"),
            evidence["batch_id"],
            ("burst",),
        )
        return update_burst_traffic(evidence, events, raw_packet)

    rig.log_stage(
        "触发",
        "密集发送40份同一目标时间的广播，检查首末报文实际发送跨度小于1秒。",
    )
    for packet_index in range(evidence["expected_packet_count"]):
        rig.source.schedule_raw(
            raw_packet,
            (rig.settings["broadcast_address"], 123),
            max(0, evidence["target_monotonic"] - time.monotonic()),
            "burst",
            evidence["batch_id"],
        )
    rig.wait(
        lambda remaining: capture_traffic(),
        3,
        "本批四十份突发广播实际发送",
    )
    require(
        evidence["send_span_seconds"] < 1,
        "广播发送跨度达到一秒，未形成预期突发触发。",
    )
    require(evidence["same_target"], "本批突发广播未使用同一目标报文。")


def _observe_burst_clock(rig, evidence):
    rig.log_stage(
        "观察", "等待设备在3秒内到达本批目标时间，再观察4秒自然走时。"
    )
    first_clock = rig.wait(
        lambda remaining: _capture_burst_clock(rig, evidence, initial=True),
        3,
        "设备时钟到达本批广播目标时间",
    )
    evidence["observations"].append(first_clock)
    rig.observe(4, lambda: _capture_burst_clock(rig, evidence), 0.1)
    _capture_burst_clock(rig, evidence)
    require(
        len(evidence["observations"]) >= 2,
        "密集广播后的设备时钟观察样本不足。",
    )
    after_rx = rig.counters()["SntpPktClientResponseRx"]
    evidence.update(
        after_rx=after_rx, receive_delta=after_rx - evidence["before_rx"]
    )


def run_broadcast_burst(rig, direction=1):
    evidence, raw_packet, cursor = _prepare_burst(rig, direction)
    try:
        _send_burst(rig, evidence, raw_packet, cursor)
        _observe_burst_clock(rig, evidence)
        _verify_burst_followup(rig, evidence)
    finally:
        rig.recorder(evidence)


def _verify_client_cycle(rig, mode, offset_seconds):
    """每次启用使用可辨识的新目标，拒绝只更新同步状态的伪成功。"""
    rig.source.configure(reply_enabled=False, broadcast_enabled=False)
    rig.clock_touched = True
    rig.source.clock.set_offset(offset_seconds)
    rig.initial_client(mode)
    cursor = rig.resume(mode)
    evidence = dict(
        cursor=cursor,
        offset_seconds=offset_seconds,
        passed=False,
    )
    try:
        rig.samples(2, cursor, 8)
        evidence["status"] = rig.wait_state(
            dict(
                state="sync",
                time_source="sntp",
                alarms=("N", "N", "N"),
                operation_status="local system clock synchronized",
            ),
            8,
        )
        evidence["clock"] = rig.assert_clock_near_source()
        evidence["passed"] = True
        return evidence
    finally:
        rig.recorder(dict(kind="lifecycleCalibration", **evidence))


def run_stability(rig, variant):
    validate_variant("TC-15", variant)
    if variant in ("broadcastBurst", "broadcastBurstNegative"):
        return run_broadcast_burst(
            rig, -1 if variant == "broadcastBurstNegative" else 1
        )
    if variant in ("server", "shared"):
        rig.prepare_server_access()
        rig.configure(["sntp server tssm enable"], dict(server_tssm=True))
    mode = "broadcast" if variant in ("broadcast", "shared") else "unicast"
    rig.source.configure(
        reply_enabled=mode == "unicast",
        broadcast_enabled=mode == "broadcast",
    )
    for cycle_index in range(30):
        rig.log_stage(
            "循环启停",
            f"开始第 {cycle_index + 1}/30 轮，"
            "关闭后重新开启所测功能并检查校时或应答。",
        )
        rig.configure(["no sntp client enable", "sntp server disable"])
        if variant != "server":
            _verify_client_cycle(rig, mode, 5 if cycle_index % 2 == 0 else -5)
        if variant in ("server", "shared"):
            rig.configure(["sntp server enable"], dict(server_enabled=True))
            rig.verify_server_ready()
        rig.recorder(
            dict(
                kind="lifecycleCycle",
                cycle=cycle_index + 1,
                combination=variant,
            )
        )
        rig.configure(
            ["no sntp client enable", "sntp server disable"],
            dict(client_enabled=False, server_enabled=False),
        )
    rig.log_stage("最终验证", "循环结束后再次启用所测功能，验证仍可正常工作。")
    if variant != "server":
        _verify_client_cycle(rig, mode, 0)
        cursor = rig.source.cursor()
        evidence = dict(
            kind="lifecycleFollowup",
            cursor=cursor,
            offset_seconds=0.5,
            passed=False,
        )
        try:
            rig.source.clock.shift(0.5)
            rig.samples(2, cursor, 8)
            evidence["status"] = rig.wait_state(
                dict(state="sync", time_source="sntp"), 8
            )
            evidence["clock"] = rig.assert_clock_near_source()
            evidence["passed"] = True
        finally:
            rig.recorder(evidence)
    if variant in ("server", "shared"):
        rig.configure(["sntp server enable"])
        rig.verify_server_ready()
