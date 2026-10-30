"""交换机 SNTP 服务端响应与 TSSM 场景。"""

import time
from dataclasses import replace

from libraries.sntp.checks import require
from libraries.sntp.scenarios.variants import validate_variant
from protocols.sntp.packet import (
    NtpPacket,
    pack_timestamp,
)


def run_device_server(rig, variant):
    validate_variant("TC-13", variant)
    service_state, kind, value_text = variant.split(":")
    rig.log_stage(
        "准备",
        {
            "both": "开启交换机校时与对外应答两项功能，并先完成校时同步。",
            "init": "交换机尚未首次同步，开启对外应答功能。",
            "server": "关闭交换机校时功能，仅开启对外应答功能。",
        }[service_state],
    )
    if service_state == "both":
        rig.baseline()
        rig.configure(["sntp server enable"], dict(server_enabled=True))
    elif service_state == "init":
        rig.source.configure(reply_enabled=False)
        rig.initial_client()
        rig.configure(["sntp server enable"], dict(server_enabled=True))
        require(
            rig.status()["state"] == "init",
            "未同步通告场景必须处于首次同步之前。",
        )
    else:
        rig.source.configure(reply_enabled=False)
        rig.configure(
            [
                "no sntp client enable",
                "sntp server enable",
                "sntp server tssm enable",
            ],
            dict(client_enabled=False, server_enabled=True, server_tssm=True),
        )
    rig.prepare_server_access()
    rig.verify_server_ready()
    expected_reply = True
    packet = NtpPacket(mode=3, transmit=pack_timestamp(time.time()))
    if kind == "valid":
        request_mode, version = (int(value) for value in value_text.split(","))
        rig.log_stage(
            "触发",
            f"发送模式 {request_mode}、版本 {version} 的合法服务端请求。",
        )
        packet = replace(packet, mode=request_mode, version=version)
    elif kind == "mode":
        rig.log_stage(
            "触发", f"发送模式字段为 {value_text} 的非法请求，预期不应答。"
        )
        packet = replace(packet, mode=int(value_text))
        expected_reply = False
    elif kind == "version":
        rig.log_stage(
            "触发", f"发送版本为 {value_text} 的非法请求，预期不应答。"
        )
        packet = replace(packet, version=int(value_text))
        expected_reply = False
    elif kind == "short":
        rig.log_stage(
            "触发", f"发送长度为 {value_text} 字节的短请求，预期不应答。"
        )
        packet = packet.encode(int(value_text))
        expected_reply = False
    elif kind == "tssm":
        rig.log_stage(
            "触发",
            f"服务端产品标识校验{'开启' if value_text == 'on' else '关闭'}，"
            "发送缺少产品标识的请求。",
        )
        packet = replace(packet, reference_id=bytes(4))
        expected_reply = value_text == "off"
        if expected_reply:
            before_client_check = rig.status()["client_tssm"]
            rig.configure(
                ["sntp server tssm disable"],
                dict(server_tssm=False, client_tssm=before_client_check),
            )
    elif kind == "timeout":
        rig.log_stage(
            "触发",
            "停止校时报文至交换机超时守时，再检查其对外应答仍声明未同步。",
        )
        rig.source.configure(reply_enabled=False)
        rig.wait_state(dict(state="freerun", reason="timeout"), 16)
        service_state = "server"
    reply = rig.probe(packet, expected_reply)
    if not expected_reply:
        rig.verify_server_ready()
    if reply:
        require(
            (reply.li, reply.stratum)
            == ((0, 1) if service_state == "both" else (3, 0)),
            "交换机应答中的LI同步指示或层级值与当前同步状态不符。",
        )
