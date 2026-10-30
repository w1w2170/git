"""读取现场参数，校验设备地址、测试电脑地址和串口名。"""

import ipaddress
import runpy
from pathlib import Path

from libraries.device.settings import (
    CONSOLE_BAUD_RATE,
    CONSOLE_ENCODING,
    DEVICE_UTC_OFFSET_HOURS,
    PROJECT_ROOT,
)
from libraries.errors import EnvironmentSetupError

ENVIRONMENT_FIELDS = (
    "serial_port",
    "device_ip",
    "source_ip",
    "secondary_source_ip",
    "broadcast_address",
)
IPV4_FIELDS = (
    "device_ip",
    "source_ip",
    "secondary_source_ip",
    "broadcast_address",
)
METADATA_FIELDS = (
    *ENVIRONMENT_FIELDS,
    "baud_rate",
    "console_encoding",
    "device_utc_offset_hours",
)


def load_local_settings(config_path=None, *, fields=ENVIRONMENT_FIELDS):
    """按调用方声明的字段读取，必填要求由专项校验。"""
    config_path = (
        Path(config_path)
        if config_path is not None
        else PROJECT_ROOT / "config/lab_local.py"
    )
    if not config_path.is_file():
        raise EnvironmentSetupError(
            "请先复制 config/lab_example.py 为 config"
            "/lab_local.py 并填写现场参数。"
        )
    try:
        local_values = runpy.run_path(str(config_path))
        return {field: local_values.get(field.upper()) for field in fields}
    except Exception as error:
        raise EnvironmentSetupError(
            f"本地环境文件读取失败：{type(error).__name__}"
        ) from error


def validate_environment(local_values, *, required_fields):
    """校验现场参数的必填要求、IPv4 地址和串口名。"""
    missing_fields = [
        field_name
        for field_name in required_fields
        if local_values.get(field_name) in (None, "")
    ]
    if missing_fields:
        raise EnvironmentSetupError(
            "缺少必填环境参数：" + "、".join(missing_fields)
        )
    settings = {
        field_name: local_values[field_name]
        for field_name in ENVIRONMENT_FIELDS
        if local_values.get(field_name) not in (None, "")
    }
    for field_name in IPV4_FIELDS:
        if field_name not in settings:
            continue
        try:
            address = ipaddress.IPv4Address(settings[field_name])
            if (
                address.is_unspecified
                or address.is_multicast
                or address.is_loopback
            ):
                raise ValueError("必须是实际测试网络的 IPv4 地址。")
        except (
            ValueError,
            TypeError,
            LookupError,
            OSError,
            OverflowError,
        ) as error:
            raise EnvironmentSetupError(
                f"本地硬件参数无效：{field_name}：{error}"
            ) from error
        settings[field_name] = str(address)
    if "serial_port" in settings and (
        not isinstance(settings["serial_port"], str)
        or not settings["serial_port"].strip()
    ):
        raise EnvironmentSetupError(
            "本地硬件参数无效：serial_port 必须是非空端口名。"
        )
    settings.update(
        baud_rate=CONSOLE_BAUD_RATE,
        console_encoding=CONSOLE_ENCODING,
        device_utc_offset_hours=DEVICE_UTC_OFFSET_HOURS,
    )
    return settings
