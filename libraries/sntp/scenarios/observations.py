"""异常流量观察使用的事件筛选、证据计算和判定。"""

from libraries.sntp.checks import require
from protocols.sntp.packet import NtpPacket, unpack_timestamp


def check_broadcast_filter_traffic(evidence):
    """来源过滤须先形成本轮真实错误广播，再判定设备是否拒收。"""
    events = evidence["sent_events"]
    require(
        len({event["sequence"] for event in events}) >= 2,
        "未确认本轮至少两份错误来源广播实际发送。",
    )
    for event in events:
        require(
            event["kind"] == "broadcast"
            and event["sequence"] > evidence["cursor"]
            and evidence["trigger_monotonic"]
            <= event["monotonic"]
            <= evidence["observation_end_monotonic"]
            and event["source"] == evidence["expected_source"]
            and event["peer"] == evidence["expected_peer"],
            "错误来源广播的发送批次、来源或目标不符。",
        )
        raw_packet = bytes.fromhex(event["raw_hex"])
        require(len(raw_packet) == 48, "来源过滤使用的广播报文长度不符。")
        packet = NtpPacket.decode(raw_packet)
        expected_utc = (
            evidence["target_utc"]
            + event["monotonic"]
            - evidence["trigger_monotonic"]
        )
        transmit_utc = unpack_timestamp(packet.transmit, expected_utc)
        require(
            (
                packet.version,
                packet.mode,
                packet.li,
                packet.stratum,
                packet.reference_id,
            )
            == (4, 5, 0, 1, b"TSSM")
            and transmit_utc is not None
            and abs(transmit_utc - expected_utc) <= 1,
            "错误来源广播未携带合法广播头和预期的错误时间。",
        )


def correlated_events(events, request_id, kinds):
    return [
        event
        for event in events
        if event.get("request_id") == request_id and event["kind"] in kinds
    ]


def update_burst_traffic(evidence, events, raw_packet):
    evidence.update(
        sent_packet_count=len(events),
        sent_sequences=[event["sequence"] for event in events],
        send_span_seconds=(
            events[-1]["monotonic"] - events[0]["monotonic"]
            if events
            else None
        ),
        same_target=all(
            event["raw_hex"] == raw_packet.hex() for event in events
        ),
    )
    return len(events) == evidence["expected_packet_count"]


def measure_target_clock(clock_data, evidence):
    expected_utc = (
        evidence["target_utc"]
        + clock_data["monotonic"]
        - evidence["target_monotonic"]
    )
    error_seconds = clock_data["utc_seconds"] - expected_utc
    tolerance = evidence["clock_tolerance_seconds"]
    clock_data.update(
        expected_utc_seconds=expected_utc,
        target_error_seconds=error_seconds,
        within_target=(
            -tolerance - clock_data["duration_seconds"]
            <= error_seconds
            <= tolerance
        ),
    )
    return clock_data


def update_late_traffic(evidence, events, request, after_rx):
    replies = [event for event in events if event["kind"] == "reply"]
    duplicates = [event for event in events if event["kind"] == "duplicate"]
    evidence.update(
        after_rx=after_rx,
        receive_delta=after_rx - evidence["before_rx"],
        reply_count=len(replies),
        duplicate_count=len(duplicates),
        sent_sequences=[event["sequence"] for event in events],
        reply_delay_seconds=(
            replies[0]["monotonic"] - request["monotonic"] if replies else None
        ),
        same_payload=bool(replies)
        and all(
            event["raw_hex"] == replies[0]["raw_hex"] for event in duplicates
        ),
    )


def check_late_traffic(evidence):
    require(
        evidence["reply_count"] == 1 and evidence["duplicate_count"] == 2,
        "未确认同一请求的一份迟到应答和两份重复包实际发送。",
    )
    require(
        evidence["reply_delay_seconds"] >= 3,
        "应答未越过三秒接收期限，迟到触发未生效。",
    )
    require(evidence["same_payload"], "重复包内容与本轮迟到应答不同。")
