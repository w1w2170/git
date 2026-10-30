"""配置、恢复默认命令及客户端和服务端开关。"""

import time

from libraries.device.console import ERROR_EXPRESSION
from libraries.errors import NotCoveredError
from libraries.sntp.checks import require
from libraries.sntp.scenarios.variants import validate_variant
from protocols.sntp.packet import (
    NtpPacket,
    pack_timestamp,
)


def run_configuration(rig, variant):
    validate_variant("TC-01", variant)
    rig.source.configure(reply_enabled=False)
    rig.configure(["no sntp client enable", "sntp server disable"])
    if variant.startswith("invalid:"):
        command_text = variant.split(":", 1)[1].replace(
            "{device_ip}", rig.settings["device_ip"]
        )
        if command_text.endswith("{longArgument}"):
            command_text = command_text.replace("{longArgument}", "A" * 300)
        before_configuration = rig.read_configuration_with_temporary_mode()
        rig.log_stage("触发", f"执行预期被拒绝的命令：{command_text}")
        output_text = rig.console.execute(command_text, expect_error=True)
        require(
            bool(ERROR_EXPRESSION.search(output_text)),
            "故意非法命令未返回可识别的错误。",
        )
        require(
            rig.read_configuration_with_temporary_mode()
            == before_configuration,
            "非法命令导致部分配置生效。",
        )
        return
    if rig.expectations["default_server_ip"] is None:
        raise NotCoveredError(
            (
                "设备型号的 SNTP 默认服务器地址尚未登记，"
                "本配置数据集未覆盖；其他数据集继续执行。"
            )
        )
    maximum_interval = rig.expectations["maximum_request_interval_seconds"]
    settings_to_check = [
        ("sntp client mode broadcast", dict(mode="broadcast")),
        (
            f"sntp client server-ip {rig.settings['source_ip']}",
            dict(server_ip=rig.settings["source_ip"]),
        ),
        (
            "no sntp client mode",
            dict(mode=rig.expectations["default_mode"]),
        ),
        (
            f"sntp client request-interval {maximum_interval}",
            dict(interval_seconds=maximum_interval),
        ),
        ("sntp client tssm disable", dict(client_tssm=False)),
        ("sntp client stratum disable", dict(stratum_check=False)),
        ("sntp server tssm disable", dict(server_tssm=False)),
        (
            "no sntp client server-ip",
            dict(server_ip=rig.expectations["default_server_ip"]),
        ),
        (
            "no sntp client request-interval",
            dict(
                interval_seconds=rig.expectations[
                    "default_request_interval_seconds"
                ]
            ),
        ),
        ("sntp client request-interval 1", dict(interval_seconds=1)),
    ]
    for command_text, expected in settings_to_check:
        rig.log_stage(
            "触发", "设置参数或恢复默认值，再查询确认：" + command_text
        )
        rig.configure([command_text], expected)
    before_counters = rig.counters()
    rig.log_stage(
        "触发",
        "重复设置相同请求周期并关闭校时与对外应答，检查是否仍有请求发出。",
    )
    for command_text, expected in settings_to_check[-1:] * 2:
        rig.configure([command_text], expected)
    rig.configure(["no sntp client enable", "sntp server disable"] * 2)
    rig.observe(3)
    require(
        rig.counters()["SntpPktClientRequestTx"]
        == before_counters["SntpPktClientRequestTx"],
        "关闭状态或重复配置增加了客户端请求。",
    )
    rig.baseline()

    cursor = rig.source.cursor()
    window_start = time.monotonic()
    rig.log_stage(
        "触发",
        "重复启用已同步的交换机校时功能，检查同步状态不重置、请求不额外增加。",
    )
    rig.configure(
        ["sntp client enable", "sntp client enable"],
        dict(client_enabled=True),
    )
    require(
        rig.status()["state"] == "sync",
        "重复启用客户端重置了已经同步的状态。",
    )
    rig.observe(3)
    window_end = time.monotonic()
    requests = [
        event
        for event in rig.source.events_since(cursor, "request")
        if window_start <= event["monotonic"] <= window_end
    ]
    window_seconds = window_end - window_start
    minimum_interval = 0.8
    maximum_requests = int(window_seconds) + 1
    rig.recorder(
        dict(
            kind="repeatedEnableRequests",
            window_start=window_start,
            window_end=window_end,
            window_seconds=window_seconds,
            maximum_requests=maximum_requests,
            requests=requests,
        )
    )
    require(
        len(requests) <= maximum_requests
        and all(
            right["monotonic"] - left["monotonic"] >= minimum_interval
            for left, right in zip(requests, requests[1:])
        ),
        "重复启用客户端增加了额外请求流。",
    )


def run_switches(rig, variant):
    validate_variant("TC-12", variant)
    mode, combination = variant.split(":")
    rig.baseline(mode)
    rig.prepare_server_access()
    rig.configure(["sntp server enable"], dict(server_enabled=True))
    rig.verify_server_ready()
    client_enabled = combination in ("client", "both")
    server_enabled = combination in ("server", "both")
    rig.log_stage(
        "触发",
        f"交换机校时功能{'开启' if client_enabled else '关闭'}，"
        f"交换机对外应答功能{'开启' if server_enabled else '关闭'}；"
        "验证校时与应答。",
    )
    rig.configure(
        [
            "sntp client enable"
            if client_enabled
            else "no sntp client enable",
            "sntp server enable" if server_enabled else "sntp server disable",
        ],
        dict(client_enabled=client_enabled, server_enabled=server_enabled),
    )
    if client_enabled:
        rig.clock_touched = True
        rig.source.clock.shift(0.5)
        rig.samples(2)
        rig.wait_state(dict(state="sync", time_source="sntp"), 8)
        rig.assert_clock_near_source()
    else:
        before_tx = rig.counters()["SntpPktClientRequestTx"]
        cursor = rig.source.cursor()
        rig.clock_touched = True
        rig.source.clock.shift(7200)
        rig.observe(3)
        require(
            rig.counters()["SntpPktClientRequestTx"] == before_tx
            and not rig.source.events_since(cursor, "request"),
            "关闭客户端后仍发送请求。",
        )
        rig.check_real_time_unchanged()
    probe_errors = []
    for request_mode in (1, 3):
        evidence = dict(
            kind="switchProbe",
            mode=mode,
            client_enabled=client_enabled,
            server_enabled=server_enabled,
            request_mode=request_mode,
            request_version=4,
            passed=False,
        )
        try:
            reply = rig.probe(
                NtpPacket(
                    version=4,
                    mode=request_mode,
                    transmit=pack_timestamp(time.time()),
                ),
                expected_reply=server_enabled,
            )
            if reply:
                evidence.update(li=reply.li, stratum=reply.stratum)
                require(
                    (reply.li, reply.stratum)
                    == ((0, 1) if client_enabled else (3, 0)),
                    "服务端同步通告不符。",
                )
            evidence["passed"] = True
        except BaseException as error:
            evidence.update(error_type=type(error).__name__, reason=str(error))
            # 普通功能失败继续检查另一种请求，停止或环境异常立即向外传播。
            if not isinstance(error, AssertionError) or getattr(
                error, "ROBOT_EXIT_ON_FAILURE", False
            ):
                raise
            probe_errors.append(f"Mode={request_mode}：{error}")
        finally:
            rig.recorder(evidence)
    require(not probe_errors, "服务端应答检查失败：" + "；".join(probe_errors))
