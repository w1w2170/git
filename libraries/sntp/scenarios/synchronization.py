"""单播、广播、周期、超时及运行模式切换场景。"""

import statistics
import time

from libraries.sntp.checks import require
from libraries.sntp.measurement import (
    check_phase_near,
    check_request_intervals,
)
from libraries.sntp.scenarios import deadlines
from libraries.sntp.scenarios.observations import (
    check_broadcast_filter_traffic,
)
from libraries.sntp.scenarios.variants import validate_variant
from protocols.sntp.clock import ReferenceClock
from protocols.sntp.packet import (
    EMPTY_TIMESTAMP,
    NtpPacket,
)
from protocols.sntp.server import PacketOptions


def run_unicast(rig, variant):
    validate_variant("TC-02", variant)
    offset_seconds = float(variant)
    rig.baseline(offset_seconds=offset_seconds)
    if offset_seconds:
        return
    cursor = rig.source.cursor()
    rig.wait(
        lambda remaining: len(rig.source.events_since(cursor, "request")) >= 3,
        6,
        "三轮单播请求",
    )
    request_events = rig.source.events_since(cursor, "request")[:3]
    for event_data in request_events:
        packet = NtpPacket.decode(bytes.fromhex(event_data["raw_hex"]))
        require(
            packet.version == 4
            and packet.mode == 3
            and packet.transmit != EMPTY_TIMESTAMP,
            "交换机请求的版本、报文模式或发送时间戳（T3）无效。",
        )
    rig.assert_clock_near_source()


def run_request_interval(rig, variant):
    validate_variant("TC-03", variant)
    rig.baseline()
    stages = []
    for interval_seconds in (1, 5, 1):
        rig.log_stage("触发", f"将单播请求周期改为 {interval_seconds} 秒。")
        rig.configure(
            [f"sntp client request-interval {interval_seconds}"],
            dict(interval_seconds=interval_seconds),
        )
        cursor = rig.source.cursor()
        rig.wait(
            lambda remaining: (
                len(rig.source.events_since(cursor, "request")) >= 1
            ),
            8,
            "周期修改后的首次请求（不计入稳定周期）",
        )
        rig.wait(
            lambda remaining: (
                len(rig.source.events_since(cursor, "request")) >= 7
            ),
            6 * (interval_seconds + 1.5),
            "首轮之后六份稳定请求",
        )
        events = rig.source.events_since(cursor, "request")[:7]
        intervals = check_request_intervals(events[1:], interval_seconds)
        stages.append(statistics.median(intervals))
        rig.recorder(
            dict(
                kind="requestInterval",
                configured_seconds=interval_seconds,
                first_request=events[0],
                stable_requests=events[1:],
                intervals=intervals,
            )
        )
    require(
        stages[1] - max(stages[0], stages[2]) > 2,
        f"运行中周期调大和恢复未形成可辨识变化：{stages}",
    )


def run_unicast_timeout(rig, variant):
    validate_variant("TC-04", variant)
    if variant == "init":
        rig.log_stage(
            "触发", "尚未首次同步时停止应答，确认三轮请求后仍为初始状态。"
        )
        rig.source.configure(reply_enabled=False)
        rig.initial_client()
        cursor = rig.source.cursor()
        rig.wait(
            lambda remaining: (
                len(rig.source.events_since(cursor, "request")) >= 3
            ),
            16,
            "初始态三轮请求",
        )
        rig.observe(3.2)
        require(
            rig.status()["state"] == "init",
            "从未同步时无响应不应离开初始态。",
        )
        rig.clock_touched = True
        rig.source.clock.set_offset(7200)
        rig.resume("unicast")
        rig.wait_state(dict(state="sync", time_source="sntp"), 8)
        rig.wait_new_unicast_request()
        rig.assert_clock_near_source()
        return
    rig.baseline()
    if variant == "retryReset":
        rig.log_stage(
            "触发",
            "按实际请求安排两轮无应答、一次正常应答、两轮无应答和再次正常应答。",
        )
        request_indices = []

        def request_handler(
            source, raw_request, peer, received_utc, event_data
        ):
            request_indices.append(event_data["request_index"])
            if len(request_indices) == 3 or len(request_indices) >= 6:
                source.reply(
                    raw_request,
                    peer,
                    received_utc,
                    request_id=event_data["sequence"],
                )

        rig.source.configure(request_handler=request_handler)
        deadline = time.monotonic() + 28
        while len(request_indices) < 6 and time.monotonic() < deadline:
            require(
                rig.status()["state"] == "sync",
                "两轮失败被误计为连续三轮失败。",
            )
            rig.observe(0.2)
        require(len(request_indices) >= 6, "未完成两次两轮失败观察。")
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        return
    rig.log_stage(
        "触发", "先正常应答一次，再连续三轮不应答，检查单播超时检测。"
    )
    failed_requests = []
    armed = []

    def stop_after_success(source, raw_request, peer, received_utc, event):
        if not armed:
            source.reply(
                raw_request, peer, received_utc, request_id=event["sequence"]
            )
            armed.append(event)
        else:
            failed_requests.append(event)

    rig.source.configure(request_handler=stop_after_success)
    deadlines.unicast_timeout(rig, failed_requests)
    rig.source.clock.shift(0.5)
    rig.clock_touched = True
    rig.resume("unicast")
    rig.wait_state(
        dict(state="sync", time_source="sntp", alarms=("N", "N", "N")), 8
    )
    rig.samples(2)
    rig.assert_clock_near_source()


def run_broadcast(rig, variant):
    validate_variant("TC-05", variant)
    rig.baseline("broadcast")
    if variant == "normal":
        rig.clock_touched = True
        rig.source.clock.shift(0.5)
        rig.samples(2)
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        rig.assert_clock_near_source()
        rig.log_stage(
            "观察", "连续观察3秒，确认广播客户端不主动发送单播请求。"
        )
        before_counters = rig.counters()
        cursor = rig.source.cursor()
        rig.observe(3)
        require(
            rig.counters()["SntpPktClientRequestTx"]
            == before_counters["SntpPktClientRequestTx"],
            "广播模式仍主动发单播请求。",
        )
        require(
            not rig.source.events_since(cursor, "request"),
            "时间源收到广播模式设备发出的模式3单播请求。",
        )
        return
    evidence = dict(
        kind="broadcastSourceFilter",
        source=variant,
        baseline_observations=[],
        before_rx=None,
        after_rx=None,
        sent_events=[],
        recovered=False,
    )
    wrong_source = None
    wrong_cursor = None
    try:
        evidence["before_rx"] = rig.broadcast_receive_baseline(
            evidence["baseline_observations"]
        )
        source_ip = rig.settings[
            "secondary_source_ip" if variant == "wrongIp" else "source_ip"
        ]
        source_port = 123 if variant == "wrongIp" else 124
        wrong_source = rig.auxiliary_source(source_ip, source_port)
        evidence.update(
            expected_source=[source_ip, source_port],
            expected_peer=[rig.settings["broadcast_address"], 123],
        )
        rig.log_stage(
            "触发",
            "停止正常广播，改由错误源"
            + ("地址" if variant == "wrongIp" else "端口")
            + "发送错误时间，观察过滤行为。",
        )
        rig.clock_touched = True
        rig.source.clock.shift(7200)
        evidence.update(
            target_utc=time.time() + 7200,
            trigger_monotonic=time.monotonic(),
        )
        wrong_cursor = wrong_source.configure(
            reply_enabled=False, broadcast_enabled=True
        )
        evidence["cursor"] = wrong_cursor
        rig.wait_state(
            dict(state="freerun", reason="timeout", alarms=("Y", "Y", "N")),
            5,
        )
        evidence["observation_end_monotonic"] = time.monotonic()
        evidence["sent_events"] = wrong_source.events_since(
            wrong_cursor, "broadcast"
        )
        check_broadcast_filter_traffic(evidence)
        evidence["after_rx"] = rig.counters()["SntpPktClientResponseRx"]
        require(
            evidence["after_rx"] == evidence["before_rx"],
            "错误来源广播增加了有效接收计数；"
            f"稳定基准 {evidence['before_rx']}，"
            f"观察后 {evidence['after_rx']}。",
        )
        rig.check_real_time_unchanged()
        wrong_source.configure(reply_enabled=False)
        rig.source.clock.set_offset(0)
        recovery_cursor = rig.resume("broadcast")
        evidence["recovery_cursor"] = recovery_cursor
        rig.samples(2, recovery_cursor)
        rig.wait_state(
            dict(state="sync", time_source="sntp", alarms=("N", "N", "N")), 8
        )
        evidence["recovery_clock"] = rig.assert_clock_near_source()
        evidence["recovered"] = True
    finally:
        if wrong_source is not None and wrong_cursor is not None:
            try:
                evidence.setdefault(
                    "observation_end_monotonic", time.monotonic()
                )
                evidence["sent_events"] = [
                    event
                    for event in wrong_source.events_since(
                        wrong_cursor, "broadcast"
                    )
                    if event["monotonic"]
                    <= evidence["observation_end_monotonic"]
                ]
            except RuntimeError as error:
                evidence["source_error"] = str(error)
        rig.recorder(evidence)


def run_poll(rig, variant):
    validate_variant("TC-06", variant)
    rig.baseline("broadcast")
    if variant.startswith("invalid:"):
        rig.log_stage(
            "触发", "发送Poll=10的无效广播，只检查显示的广播接收超时仍为3秒。"
        )
        options = (
            PacketOptions(poll=10, version=5)
            if variant.endswith("version")
            else PacketOptions(poll=10, zero_transmit=True)
        )
        rig.resume("broadcast", options)
        status_data = rig.wait_state(
            dict(state="freerun", reason="source error"), 2
        )
        require(
            status_data["receive_timeout_seconds"]
            == rig.expectations["broadcast_timeout_multiplier"],
            "无效样本通过 Poll 改写了广播超时配置。",
        )
        rig.observe(5)
        require(
            rig.status()["receive_timeout_seconds"]
            == rig.expectations["broadcast_timeout_multiplier"],
            "持续无效流量改写了广播超时配置。",
        )
        return
    poll_value = int(variant)
    expected_timeout = (
        rig.expectations["broadcast_timeout_multiplier"] * (2**poll_value)
        if rig.expectations["broadcast_poll_minimum"]
        <= poll_value
        <= rig.expectations["broadcast_poll_maximum"]
        else rig.expectations["invalid_poll_timeout_seconds"]
    )
    rig.log_stage(
        "触发",
        f"发送轮询指数为 {poll_value} 的广播，"
        f"预期接收超时配置为 {expected_timeout} 秒。",
    )
    rig.resume("broadcast", PacketOptions(poll=poll_value))
    rig.wait_state(dict(receive_timeout_seconds=expected_timeout), 2)
    if poll_value == 1:
        rig.log_stage(
            "触发",
            "广播校时期间将单播周期改为2秒再改回1秒，检查广播超时值不变且不发单播请求。",
        )
        for interval_seconds in (2, 1):
            before_tx = rig.counters()["SntpPktClientRequestTx"]
            rig.configure(
                [f"sntp client request-interval {interval_seconds}"],
            )
            require(
                rig.status()["receive_timeout_seconds"] == expected_timeout,
                "单播周期改变了广播超时配置。",
            )
            rig.observe(3)
            require(
                rig.counters()["SntpPktClientRequestTx"] == before_tx,
                "广播期间周期修改导致单播请求。",
            )
            require(
                rig.read_configuration_with_temporary_mode()[
                    "interval_seconds"
                ]
                == interval_seconds,
                "广播期间修改的单播周期未生效。",
            )
            rig.wait_state(dict(receive_timeout_seconds=expected_timeout), 2)
    if poll_value in (0, 1):
        rig.log_stage("触发", "停止广播，同时验证期限前不超时、期限后应超时。")
        deadlines.broadcast_timeout(rig, poll_value)


def run_transitions(rig, variant):
    validate_variant("TC-14", variant)
    rig.baseline()
    rig.clock_touched = True
    rig.log_stage(
        "准备",
        "保留切换前的一次请求；切换后暂不发新报文，先单独发送快0.5秒的旧应答。",
    )
    held_requests = []

    def hold_request(source, raw_request, peer, received_utc, event_data):
        held_requests.append((raw_request, peer, received_utc, event_data))

    rig.source.configure(request_handler=hold_request)
    rig.wait(
        lambda remaining: bool(held_requests),
        3,
        "保留一份真实在途请求的延迟应答",
    )
    raw_request, peer, received_utc, request = held_requests[0]
    old_phase = rig.reference_phase()
    new_source = rig.source
    evidence = dict(kind="transitionEvidence", target=variant, request=request)
    try:
        rig.source.configure(reply_enabled=False)
        if variant == "mode":
            rig.configure(
                ["sntp client mode broadcast"], dict(mode="broadcast")
            )
        else:
            new_clock = ReferenceClock()
            new_clock.set_target(rig.source.clock.now() - 0.5)
            new_source = rig.auxiliary_source(
                rig.settings["secondary_source_ip"], 123, clock=new_clock
            )
            new_source.configure(reply_enabled=False)
            secondary_ip = rig.settings["secondary_source_ip"]
            rig.configure(
                [f"sntp client server-ip {secondary_ip}"],
                dict(server_ip=secondary_ip),
            )
        evidence["switched_at"] = time.monotonic()
        require(rig.status()["state"] != "init", "切换被错误重置为初始态。")
        old_clock = ReferenceClock()
        old_clock.set_target(rig.source.clock.now() + 0.5)
        cursor = rig.source.cursor()
        rig.source.reply(
            raw_request,
            peer,
            received_utc + 0.5,
            PacketOptions(delay_seconds=0.1),
            request["sequence"],
            clock=old_clock,
        )
        old_events = rig.wait(
            lambda remaining: [
                event
                for event in rig.source.events_since(cursor, "reply")
                if event.get("request_id") == request["sequence"]
            ],
            2,
            "切换后旧应答实际发送",
        )
        evidence["old_events"] = old_events
        require(
            old_events[0]["monotonic"] > evidence["switched_at"],
            "旧应答未在切换完成后发送。",
        )
        evidence["old_only_phase"] = rig.measure_clock_phase()
        check_phase_near(evidence["old_only_phase"], old_phase)
        cursor = new_source.cursor()
        if variant == "mode":
            rig.source.clock.shift(-0.5)
        new_source.configure(
            reply_enabled=variant == "source",
            broadcast_enabled=variant == "mode",
        )
        kind = "reply" if variant == "source" else "broadcast"
        evidence["new_events"] = rig.wait(
            lambda remaining: (
                events
                if len(events := new_source.events_since(cursor, kind)) >= 3
                else None
            ),
            12,
            "新模式或新时间源的三份实际样本",
        )
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        evidence["new_phase"] = rig.measure_clock_phase()
        check_phase_near(
            evidence["new_phase"], new_source.clock.now() - time.monotonic()
        )
        if variant == "mode":
            quiet_cursor = rig.source.cursor()
            rig.observe(3)
            require(
                not rig.source.events_since(quiet_cursor, "request"),
                "切换广播后仍发送单播请求。",
            )
            rig.source.configure()
            cursor = rig.source.cursor()
            rig.configure(["sntp client mode unicast"], dict(mode="unicast"))
            events = rig.wait(
                lambda remaining: (
                    items
                    if len(items := rig.source.events_since(cursor, "request"))
                    >= 7
                    else None
                ),
                16,
                "切回单播后的稳定请求",
            )
            check_request_intervals(events[1:7], 1)
        else:
            new_source.configure(reply_enabled=False)
            rig.source.configure()
            rig.configure(
                [f"sntp client server-ip {rig.settings['source_ip']}"],
                dict(server_ip=rig.settings["source_ip"]),
            )
            rig.samples(2, timeout_seconds=12)
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        evidence["recovery_clock"] = rig.assert_clock_near_source()
    finally:
        rig.recorder(evidence)
