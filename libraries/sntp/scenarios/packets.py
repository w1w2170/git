"""异常报文、接收期限及应答关联场景。"""

import time
from dataclasses import replace

from libraries.errors import NotCoveredError
from libraries.sntp.checks import require
from libraries.sntp.measurement import check_phase_near
from libraries.sntp.scenarios import deadlines
from libraries.sntp.scenarios.observations import (
    check_late_traffic,
    correlated_events,
    update_late_traffic,
)
from libraries.sntp.scenarios.variants import validate_variant
from protocols.sntp.packet import (
    NtpPacket,
    pack_timestamp,
)
from protocols.sntp.server import PacketOptions


def run_invalid_packets(rig, variant):
    validate_variant("TC-07", variant)
    mode, field_name, value_text, check_text = variant.split(":")
    value = int(value_text)
    if field_name == "length" and value > 512:
        return _run_oversized_packet(rig, mode, value)
    accepted = False
    expected_alarms = ("Y", "Y", "N")
    options = PacketOptions()
    if field_name == "length":
        options = replace(options, length=value)
        accepted = value in (48, 49, 512)
    elif field_name == "version":
        options = replace(options, version=value)
        accepted = 1 <= value <= 4
        expected_alarms = ("N", "Y", "N")
    elif field_name == "zero_transmit":
        options = replace(options, zero_transmit=True)
    elif field_name == "mode":
        options = replace(options, mode=value)
    elif field_name == "tssm":
        options = replace(options, tssm=False)
        accepted = check_text == "off"
    elif field_name == "li":
        options = replace(options, li=value)
        accepted = check_text == "off"
        expected_alarms = ("N", "Y", "N")
    elif field_name == "stratum":
        options = replace(options, stratum=value)
        accepted = check_text == "off" or 1 <= value <= 15
    rig.baseline(mode)
    if field_name == "length" and value == 0:
        return _run_empty_packet(rig, mode, options)
    if field_name == "mode":
        return _run_invalid_broadcast_mode(rig, options)
    if check_text == "off":
        command_text = (
            "sntp client tssm disable"
            if field_name == "tssm"
            else "sntp client stratum disable"
        )
        rig.configure(
            [command_text],
            {
                "client_tssm"
                if field_name == "tssm"
                else "stratum_check": False
            },
        )
    before_counters = rig.counters()
    rig.clock_touched = True
    rig.log_stage(
        "触发",
        "发送本项指定的测试报文，将当前时间源前移"
        + (
            "0.5秒；预期接受并继续校时。"
            if accepted
            else "7200秒；检查设备不出现异常跳时。"
        ),
    )
    rig.resume(
        mode,
        options,
        clock_shift_seconds=(
            rig.expectations["strict_recovery_threshold_seconds"] / 2
            if accepted
            else 7200
        ),
    )
    if accepted:
        rig.samples(2, timeout_seconds=6)
        rig.wait_state(
            dict(state="sync", time_source="sntp", alarms=("N", "N", "N")),
            8,
        )
        rig.assert_clock_near_source(tolerance_seconds=0.5)
    else:
        rig.wait_state(
            dict(
                state="freerun",
                reason="source error",
                alarms=expected_alarms,
                operation_status="server 1 not synchronized",
            ),
            2,
        )
        rig.check_real_time_unchanged()
        if field_name == "zero_transmit":
            require(
                rig.counters()["SntpPktClientResRxT3Err"]
                > before_counters["SntpPktClientResRxT3Err"],
                "发送时间戳（T3）全零没有增加错误计数。",
            )


def _run_empty_packet(rig, mode, options):
    evidence = dict(
        kind="emptyPacketEvidence",
        mode=mode,
        sent_events=[],
        clock_unchanged=False,
    )
    rig.log_stage("触发", "发送空 UDP 报文，观察3秒并核对实际发送与设备时钟。")
    try:
        cursor = rig.resume(mode, options)
        evidence["cursor"] = cursor
        rig.observe(3)
        event_kind = "reply" if mode == "unicast" else "broadcast"
        events = rig.source.events_since(cursor, event_kind)
        evidence["sent_events"] = events
        require(
            bool(events)
            and all(
                event["length"] == 0 and event["raw_hex"] == ""
                for event in events
            ),
            "未确认本轮空 UDP 报文实际发送，或发送负载并非零字节。",
        )
        rig.check_real_time_unchanged()
        evidence["clock_unchanged"] = True
    finally:
        rig.recorder(evidence)


def _run_invalid_broadcast_mode(rig, options):
    evidence = dict(
        kind="broadcastModeEvidence",
        mode=options.mode,
        baseline_observations=[],
        before_rx=None,
        after_rx=None,
        sent_sequences=[],
        clock_unchanged=False,
    )
    try:
        evidence["before_rx"] = rig.broadcast_receive_baseline(
            evidence["baseline_observations"]
        )
        rig.clock_touched = True
        rig.log_stage(
            "触发",
            f"将当前时间源前移7200秒，发送Mode={options.mode}报文，观察3秒。",
        )
        cursor = rig.resume("broadcast", options, clock_shift_seconds=7200)
        rig.observe(3)
        events = rig.source.events_since(cursor, "broadcast")
        evidence["sent_sequences"] = [event["sequence"] for event in events]
        require(
            len(events) >= 3
            and all(
                NtpPacket.decode(bytes.fromhex(event["raw_hex"])).mode
                == options.mode
                for event in events
            ),
            "未确认本轮至少3份指定Mode的广播报文实际发送。",
        )
        rig.check_real_time_unchanged()
        evidence["clock_unchanged"] = True
        evidence["after_rx"] = rig.counters()["SntpPktClientResponseRx"]
        require(
            evidence["after_rx"] == evidence["before_rx"],
            "广播模式字段错误的报文进入了客户端接收路径；"
            f"稳定基准 {evidence['before_rx']}，"
            f"观察后 {evidence['after_rx']}。",
        )
    finally:
        rig.recorder(evidence)


def _run_oversized_packet(rig, mode, length):
    """合法对照与超长包使用相同的小偏差，排除大偏差保护兜底。"""
    rig.baseline(mode)
    rig.clock_touched = True
    evidence = dict(
        kind="oversizedPacket",
        mode=mode,
        length=length,
        checks={
            name: dict(outcome="notRun")
            for name in ("accept512", "rejectOversized", "recovery")
        },
    )
    phase = "accept512"
    try:
        cursor = rig.resume(
            mode, PacketOptions(length=512), clock_shift_seconds=0.5
        )
        rig.samples(2, cursor, 6)
        evidence["control_state"] = rig.wait_state(
            dict(state="sync", time_source="sntp", alarms=("N", "N", "N")),
            8,
        )
        evidence["control_clock"] = rig.assert_clock_near_source(
            tolerance_seconds=0.5
        )
        evidence["checks"][phase]["outcome"] = "passed"
        phase = "rejectOversized"
        unchanged_phase = rig.reference_phase()
        cursor = rig.resume(
            mode, PacketOptions(length=length), clock_shift_seconds=0.5
        )
        rig.samples(3, cursor, 14 if mode == "unicast" else 8)
        kind = "reply" if mode == "unicast" else "broadcast"
        events = rig.source.events_since(cursor, kind)
        require(
            len(events) >= 3
            and all(
                len(bytes.fromhex(event["raw_hex"])) == length
                for event in events
            ),
            "没有确认本轮超长报文实际完整发送。",
        )
        evidence["sent_sequences"] = [event["sequence"] for event in events]
        evidence["rejected_phase"] = rig.measure_clock_phase()
        check_phase_near(evidence["rejected_phase"], unchanged_phase)
        evidence["checks"][phase]["outcome"] = "passed"
        phase = "recovery"
        rig.resume(mode)
        rig.samples(2, timeout_seconds=8)
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        evidence["recovery_clock"] = rig.assert_clock_near_source()
        evidence["checks"][phase]["outcome"] = "passed"
    except BaseException as error:
        evidence["checks"][phase].update(
            outcome="notCovered"
            if isinstance(error, NotCoveredError)
            else "failed",
            error_type=type(error).__name__,
            reason=str(error),
        )
        raise
    finally:
        rig.recorder(evidence)


def run_receive_deadlines(rig, variant):
    validate_variant("TC-08", variant)
    mode_text, flow_text = variant.split(":")
    rig.baseline()
    wrong_source = rig.source
    if mode_text in ("wrongPort", "wrongIp"):
        wrong_source = rig.auxiliary_source(
            rig.settings["secondary_source_ip"]
            if mode_text == "wrongIp"
            else None,
            123 if mode_text == "wrongIp" else 124,
        )
    wrong_mode = int(mode_text) if mode_text.isdigit() else 4
    rig.log_stage(
        "触发",
        "按请求发送无关报文，"
        + (
            "每0.1秒一包，共35包，检查不会重新开始本轮应答等待。"
            if flow_text == "continuous"
            else "在请求发出2.5秒后发送匹配该请求的合法应答，检查仍可校时。"
        ),
    )
    failed_requests = []
    armed = []
    handled = []

    def request_handler(source, raw_request, peer, received_utc, event_data):
        if flow_text == "continuous" and not armed:
            source.reply(
                raw_request,
                peer,
                received_utc,
                request_id=event_data["sequence"],
            )
            armed.append(event_data)
            return
        handled.append(event_data)
        if flow_text == "continuous":
            failed_requests.append(event_data)
        payload = NtpPacket(
            mode=wrong_mode,
            originate=raw_request[40:48],
            receive=pack_timestamp(received_utc),
            transmit=pack_timestamp(source.clock.now()),
        ).encode()
        for packet_index in range(35 if flow_text == "continuous" else 1):
            wrong_source.schedule_raw(
                payload,
                peer,
                packet_index * 0.1,
                request_id=event_data["sequence"],
            )
        if flow_text == "thenValid":
            source.reply(
                raw_request,
                peer,
                received_utc,
                PacketOptions(delay_seconds=2.5),
                event_data["sequence"],
            )

    cursor = rig.source.cursor()
    wrong_cursor = wrong_source.cursor()
    rig.clock_touched = True
    if flow_text == "thenValid":
        rig.source.clock.shift(0.5)
    rig.source.configure(request_handler=request_handler)
    try:
        if flow_text == "thenValid":
            rig.samples(2, cursor, 12)
            rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
            rig.assert_clock_near_source()
        else:
            deadlines.unicast_timeout(rig, failed_requests)
        for request in handled[:2]:
            wrong_events = correlated_events(
                wrong_source.events_since(wrong_cursor, "injected"),
                request["sequence"],
                ("injected",),
            )
            require(bool(wrong_events), "没有确认本轮无关报文实际发送。")
            if flow_text == "thenValid":
                replies = correlated_events(
                    rig.source.events_since(cursor, "reply"),
                    request["sequence"],
                    ("reply",),
                )
                require(
                    bool(replies)
                    and replies[0]["monotonic"] - request["monotonic"] >= 2.5
                    and wrong_events[0]["monotonic"] < replies[0]["monotonic"],
                    "没有确认本轮坏包之后、靠近期限的合法应答。",
                )
            else:
                require(
                    len(wrong_events) >= 30
                    and wrong_events[-1]["monotonic"]
                    - wrong_events[0]["monotonic"]
                    >= 2.8,
                    "本轮无关流量未实际持续覆盖三秒接收期限。",
                )
        require(len(handled) >= 2, "缺少两轮独立流量触发。")
    finally:
        rig.recorder(
            dict(
                kind="receiveDeadlineFlow",
                flow=flow_text,
                requests=list(handled),
                wrong_events=wrong_source.events_since(
                    wrong_cursor, "injected"
                ),
                replies=rig.source.events_since(cursor, "reply"),
            )
        )


def run_association(rig, variant):
    validate_variant("TC-11", variant)
    if variant in ("zero", "mismatch"):
        compatible = rig.expectations["originate_compatible"]
        if compatible is None:
            raise NotCoveredError(
                "未登记本型号的请求回显时间戳兼容预期，"
                "请配置 ORIGINATE_COMPATIBLE。"
            )
        rig.baseline()
        original_phase = rig.reference_phase()
        rig.log_stage(
            "触发",
            "将当前时间源前移0.5秒，发送请求回显时间戳（Originate）"
            + ("全零" if variant == "zero" else "与请求不匹配")
            + (
                "的应答，验证兼容采纳。"
                if compatible
                else "的应答，验证拒绝采纳。"
            ),
        )
        rig.clock_touched = True
        tracking_offset = (
            rig.expectations["strict_recovery_threshold_seconds"] / 2
        )
        rig.source.clock.shift(tracking_offset)
        rig.source.configure(PacketOptions(originate_mode=variant))
        if compatible:
            rig.accepted_offset(tracking_offset)
        rig.samples(3, timeout_seconds=6 if compatible else 14)
        if compatible:
            rig.wait_state(dict(state="sync", time_source="sntp"), 8)
            rig.assert_clock_near_source()
        else:
            check_phase_near(rig.measure_clock_phase(), original_phase)
            rig.source.configure()
            rig.samples(2, timeout_seconds=8)
            rig.wait_state(dict(state="sync", time_source="sntp"), 8)
            rig.assert_clock_near_source()
        return
    rig.baseline()
    _run_late_duplicate(rig)


def _run_late_duplicate(rig):
    held_requests = []
    cursor = rig.source.cursor()
    evidence = dict(
        kind="lateDuplicateEvidence",
        request_sequence=None,
        before_rx=None,
        after_rx=None,
        reply_count=0,
        duplicate_count=0,
        sent_sequences=[],
        observations=[],
        recovered=False,
    )

    def delayed_once(source, raw_request, peer, received_utc, event_data):
        if not held_requests:
            held_requests.append(event_data)
            source.reply(
                raw_request,
                peer,
                received_utc,
                PacketOptions(delay_seconds=3.2, duplicates=2),
                event_data["sequence"],
            )

    rig.log_stage("触发", "为同一真实请求安排3.2秒迟到应答及两份重复包。")
    rig.source.configure(request_handler=delayed_once)
    try:
        rig.wait(
            lambda remaining: bool(held_requests),
            3,
            "捕获本轮用于迟到重复注入的真实请求",
        )
        request = held_requests[0]
        evidence["request_sequence"] = request["sequence"]
        evidence["before_rx"] = rig.counters()["SntpPktClientResponseRx"]

        def capture_evidence():
            events = correlated_events(
                rig.source.events_since(cursor),
                request["sequence"],
                ("reply", "duplicate"),
            )
            after_rx = rig.counters()["SntpPktClientResponseRx"]
            update_late_traffic(evidence, events, request, after_rx)
            sample = dict(
                monotonic=time.monotonic(),
                status=rig.status(),
                response_rx=after_rx,
            )
            evidence["observations"].append(sample)
            return sample

        # 留足原有观察窗口，待迟到包和重复包处理完毕后再恢复正常流量。
        rig.log_stage(
            "观察", "观察至该请求后8秒，核对实际发送；接收增量仅作诊断。"
        )
        rig.observe(
            max(0, request["monotonic"] + 8 - time.monotonic()),
            capture_evidence,
            0.5,
        )
        capture_evidence()
        check_late_traffic(evidence)
        _recover_late_flow(rig, evidence)
    finally:
        rig.recorder(evidence)


def _recover_late_flow(rig, evidence):
    recovery_cursor = rig.source.cursor()
    rig.log_stage(
        "后续校时",
        "先恢复正常校时报文，再将当前时间源前移0.5秒，确认新报文实际校时。",
    )
    rig.clock_touched = True
    rig.source.configure()
    rig.samples(2, recovery_cursor, 8)
    synchronized = dict(
        state="sync",
        time_source="sntp",
        alarms=("N", "N", "N"),
        operation_status="local system clock synchronized",
    )
    evidence["clean_state"] = rig.wait_state(synchronized, 8)
    evidence["clean_clock"] = rig.assert_clock_near_source()
    calibration_cursor = rig.source.cursor()
    rig.source.clock.shift(0.5)
    rig.samples(2, calibration_cursor, 8)
    evidence["recovery_state"] = rig.wait_state(synchronized, 8)
    evidence["recovery_clock"] = rig.assert_clock_near_source()
    evidence["recovered"] = True
