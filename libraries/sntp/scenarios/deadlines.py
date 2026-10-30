"""根据本轮实际发包记录验证期限上下界，容纳一秒设备调度粒度。"""

import time

from libraries.sntp.checks import require
from protocols.sntp.packet import NtpPacket


def broadcast_timeout(rig, poll_value):
    threshold = 3 * 2**poll_value
    cursor = rig.source.cursor()
    rig.samples(2, cursor, 5)
    rig.wait_state(dict(state="sync"), 3)
    rig.source.configure(reply_enabled=False)
    events = rig.source.events_since(cursor, "broadcast")
    require(
        bool(events)
        and all(
            NtpPacket.decode(bytes.fromhex(event["raw_hex"])).poll
            == poll_value
            for event in events
        ),
        "断源计时前没有确认指定 Poll 的有效广播实际发送。",
    )
    last_sent = events[-1]["monotonic"]
    earliest = last_sent + threshold - 1
    latest = last_sent + threshold + 1.5
    evidence = dict(
        kind="broadcastDeadline",
        poll=poll_value,
        threshold_seconds=threshold,
        last_sent=events[-1],
        observations=[],
    )
    try:
        while time.monotonic() <= latest + 1:
            started_at = time.monotonic()
            status = rig.status()
            finished_at = time.monotonic()
            evidence["observations"].append(
                dict(start=started_at, end=finished_at, status=status)
            )
            if status["state"] == "freerun":
                require(
                    status.get("reason") == "timeout", "断源原因不是超时。"
                )
                require(finished_at >= earliest, "广播在允许期限前提前超时。")
                require(started_at <= latest, "广播未在允许期限后及时超时。")
                require(
                    any(
                        item["status"]["state"] == "sync"
                        and item["end"] >= earliest - 0.5
                        for item in evidence["observations"]
                    ),
                    "缺少接近期限下界的同步状态证据。",
                )
                return status
            require(started_at <= latest, "广播断源后仍未超时。")
            rig.observe(0.1)
        raise AssertionError("广播超时观察未完成。")
    finally:
        rig.recorder(evidence)


def unicast_timeout(rig, failed_requests, timeout_seconds=18):
    deadline = time.monotonic() + timeout_seconds
    evidence = dict(kind="unicastDeadline", observations=[])
    try:
        while time.monotonic() < deadline:
            started_at = time.monotonic()
            status = rig.status()
            finished_at = time.monotonic()
            evidence["observations"].append(
                dict(start=started_at, end=finished_at, status=status)
            )
            if status["state"] == "freerun":
                require(
                    status.get("reason") == "timeout"
                    and status["alarms"] == ("Y", "Y", "N")
                    and status.get("time_source") == "local"
                    and status.get("operation_status")
                    == "server 1 not responding",
                    "无响应或无关流量没有按超时路径处理。",
                )
                require(
                    len(failed_requests) >= 3, "未完成三轮失败就提前守时。"
                )
                require(
                    finished_at >= failed_requests[2]["monotonic"] + 2,
                    "第三轮接收在三秒期限的调度容差前提前截止。",
                )
                intervals = [
                    right["monotonic"] - left["monotonic"]
                    for left, right in zip(
                        failed_requests, failed_requests[1:]
                    )
                ]
                require(
                    all(2 <= value < 5.5 for value in intervals),
                    f"每轮请求等待被提前截止或被无关流量延长：{intervals}",
                )
                return status
            require(status["state"] == "sync", "断源期间出现非预期状态。")
            rig.observe(0.1)
        raise AssertionError("三轮失败后未在上限内进入超时守时。")
    finally:
        evidence["failed_requests"] = list(failed_requests)
        rig.recorder(evidence)
