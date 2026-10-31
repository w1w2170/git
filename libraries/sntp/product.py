"""记录中科交换机身份并解析共用的 SNTP 产品字段。"""

import ipaddress
import re
from datetime import datetime, timedelta, timezone

from libraries.device.console import clean_console_text
from libraries.device.settings import DEVICE_UTC_OFFSET_HOURS
from libraries.sntp.models import ConfigurationSnapshot, SntpStatus

CONFIGURATION_FIELDS = (
    "client_enabled",
    "server_enabled",
    "mode",
    "interval_seconds",
    "server_ip",
    "client_tssm",
    "server_tssm",
    "stratum_check",
)
OPTIONAL_CONFIGURATION_FIELDS = ("server_debug_port",)
COUNTER_NAMES = (
    "SntpPktClientRequestTx",
    "SntpPktClientResponseRx",
    "SntpPktClientResRxT3Err",
    "SntpPktServerRequestRx",
    "SntpPktServerResponseTx",
)


def parse_device_version(version_text):
    """身份字段仅用于记录，缺失或未知值不阻止测试。"""
    version_text = clean_console_text(version_text)

    def read_field(expression):
        values = re.findall(
            rf"^\s*(?:{expression})\s*[:：]\s*([^\n]+)$",
            version_text,
            re.MULTILINE | re.IGNORECASE,
        )
        return values[0].strip() if len(values) == 1 else None

    return dict(
        model=read_field(r"Product\s+type"),
        product_version=read_field(r"Product\s+Version"),
        build_info=read_field(
            r"Build(?:\s+(?:time|date|version))?|Compile(?:\s+(?:time|date))?"
        ),
    )


def _match_one(output_text, expression, field_name):
    matches = re.findall(expression, output_text, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError(f"{field_name} 缺失或重复，不能判定设备状态。")
    return matches[0].strip()


def _field(output_text, field_name):
    return _match_one(
        output_text,
        rf"^\s*{re.escape(field_name)}\s*:\s*([^\n]+)$",
        field_name,
    )


def parse_sntp_status(output_text) -> SntpStatus:
    output_text = clean_console_text(output_text)
    status_data = {}
    if re.search(r"^\s*bSntpPortIsDebug\b", output_text, re.MULTILINE):
        flag_text = _field(output_text, "bSntpPortIsDebug")
        if flag_text not in ("Y", "N"):
            raise ValueError("bSntpPortIsDebug 不是 Y/N。")
        status_data["server_debug_port"] = flag_text == "Y"
    for field_name, section_name in (
        ("client_enabled", "Client"),
        ("server_enabled", "Server"),
    ):
        status_data[field_name] = (
            _match_one(
                output_text,
                rf"^\s*\[SNTP {section_name}\]\s+(enable|disable)\s*$",
                field_name,
            )
            == "enable"
        )
    status_data["mode"] = _field(output_text, "Client telegram type")
    if status_data["mode"] not in ("unicast", "broadcast"):
        raise ValueError("设备返回未知 SNTP 模式。")
    status_data["server_ip"] = str(
        ipaddress.IPv4Address(_field(output_text, "Server IP"))
    )
    status_data["interval_seconds"] = (
        int(_field(output_text, "Unicast Poll Interval").split("(")[0])
        if status_data["mode"] == "unicast"
        else None
    )
    for field_name, cli_name in (
        ("client_tssm", "Client TSSM"),
        ("server_tssm", "Server TSSM"),
        ("stratum_check", "Client Stratum"),
    ):
        flag_text = _field(output_text, cli_name)
        if flag_text not in ("Y", "N"):
            raise ValueError(f"{cli_name} 不是 Y/N。")
        status_data[field_name] = flag_text == "Y"
    alarm_values = [
        _field(output_text, field_name)
        for field_name in ("HostTPortAlm", "HostTSrvAlm", "HostContAlm")
    ]
    if any(flag_text not in ("Y", "N") for flag_text in alarm_values):
        raise ValueError("设备告警不是 Y/N。")
    status_data["alarms"] = tuple(alarm_values)
    status_data["offset_ms"] = float(
        _field(output_text, "offset").split("(")[0]
    )
    status_data["delta_ms"] = (
        float(_field(output_text, "delta").split("(")[0])
        if status_data["mode"] == "unicast"
        else None
    )
    if status_data["client_enabled"]:
        for field_name, cli_name in (
            ("state", "Sntp state"),
            ("time_source", "Time Source"),
            ("operation_status", "g_sntpOpeStatus"),
        ):
            status_data[field_name] = _field(output_text, cli_name)
        if status_data["state"] not in ("init", "sync", "freerun", "unknown"):
            raise ValueError("设备返回未知同步状态。")
        if status_data["state"] == "freerun" or re.search(
            r"^\s*Freerun reason\s*:", output_text, re.MULTILINE
        ):
            status_data["reason"] = _field(output_text, "Freerun reason")
        else:
            status_data["reason"] = None
    if status_data["mode"] == "broadcast":
        # 兼容旧版字段名和新版增加 threshold 的格式。
        timeout_text = _match_one(
            output_text,
            r"^[ \t]*Receive timeout(?: threshold)?"
            r"[ \t]*:[ \t]*([^\n]+)$",
            "Receive timeout threshold / Receive timeout",
        )
        status_data["receive_timeout_seconds"] = int(
            timeout_text.split("(")[0]
        )
    return status_data


def parse_clock(output_text):
    output_text = clean_console_text(output_text)
    utc_text = _field(output_text, "Universal time")
    local_text = _field(output_text, "Local time")
    utc_seconds = (
        datetime.strptime(utc_text, "%Y-%m-%d %H:%M:%S")
        .replace(tzinfo=timezone.utc)
        .timestamp()
    )
    local_seconds = (
        datetime.strptime(local_text, "%Y-%m-%d %H:%M:%S")
        .replace(tzinfo=timezone.utc)
        .timestamp()
    )
    return dict(
        utc_seconds=utc_seconds, local_seconds=local_seconds, utc_text=utc_text
    )


def device_clock_command(utc_seconds):
    """设备固定北京时间，将 UTC 测试目标转换为本地日期命令。"""
    local_time = datetime.fromtimestamp(
        utc_seconds, timezone(timedelta(hours=DEVICE_UTC_OFFSET_HOURS))
    )
    date_parts = (
        local_time.year,
        local_time.month,
        local_time.day,
        local_time.hour,
        local_time.minute,
        local_time.second,
    )
    return "clock datetime " + " ".join(str(value) for value in date_parts)


def parse_counters(output_text):
    output_text = clean_console_text(output_text)
    return {
        counter_name: int(_field(output_text, counter_name))
        for counter_name in COUNTER_NAMES
    }


def configuration_fields(status_data):
    """可选能力仅在设备实际显示时进入快照，不能补造默认值。"""
    return CONFIGURATION_FIELDS + tuple(
        field_name
        for field_name in OPTIONAL_CONFIGURATION_FIELDS
        if field_name in status_data
    )


def snapshot_configuration(status_data: SntpStatus) -> ConfigurationSnapshot:
    if status_data["interval_seconds"] is None:
        raise ValueError("尚未读取单播周期，不能保存完整 SNTP 配置快照。")
    return {
        field_name: status_data[field_name]
        for field_name in configuration_fields(status_data)
    }


def client_configuration_commands(mode, server_ip, interval_seconds=1):
    """客户端关闭后使用的共用校时配置，不包含开关操作。"""
    return [
        f"sntp client mode {mode}",
        f"sntp client server-ip {server_ip}",
        f"sntp client request-interval {interval_seconds}",
        "sntp client tssm enable",
        "sntp client stratum enable",
    ]


def client_initialization_commands(mode, server_ip):
    """建立场景初始状态，同时固定服务端开关和产品标识校验。"""
    return [
        "no sntp client enable",
        "sntp server disable",
        *client_configuration_commands(mode, server_ip),
        "sntp server tssm enable",
        "sntp client enable",
    ]


def restore_commands(snapshot_data):
    return [
        "no sntp client enable",
        "sntp server disable",
        f"sntp client mode {snapshot_data['mode']}",
        f"sntp client server-ip {snapshot_data['server_ip']}",
        f"sntp client request-interval {snapshot_data['interval_seconds']}",
        "sntp client tssm "
        + ("enable" if snapshot_data["client_tssm"] else "disable"),
        "sntp client stratum "
        + ("enable" if snapshot_data["stratum_check"] else "disable"),
        "sntp server tssm "
        + ("enable" if snapshot_data["server_tssm"] else "disable"),
        *(
            [
                "sntp server debug-port "
                + (
                    "enable"
                    if snapshot_data["server_debug_port"]
                    else "disable"
                )
            ]
            if "server_debug_port" in snapshot_data
            else []
        ),
        "sntp server "
        + ("enable" if snapshot_data["server_enabled"] else "disable"),
        "sntp client enable"
        if snapshot_data["client_enabled"]
        else "no sntp client enable",
    ]
