"""读取和校验 SNTP 现场参数。"""

from libraries.errors import EnvironmentSetupError
from libraries.lab_settings import METADATA_FIELDS as LAB_METADATA_FIELDS
from libraries.lab_settings import (
    load_local_settings,
    validate_environment,
)

REQUIRED_IPV4_FIELDS = (
    "source_ip",
    "secondary_source_ip",
    "device_ip",
    "broadcast_address",
)
ENVIRONMENT_FIELDS = ("serial_port", *REQUIRED_IPV4_FIELDS)
OPTIONAL_FIELDS = ("originate_compatible",)
METADATA_FIELDS = (
    *LAB_METADATA_FIELDS,
    *OPTIONAL_FIELDS,
    "command_timeout_seconds",
    "sync_timeout_seconds",
    "poll_interval_seconds",
)


def validate_settings(local_values):
    """只接收现场参数；协议端口、等待时间和服务恢复策略由实现统一维护。"""
    settings = validate_environment(
        local_values, required_fields=ENVIRONMENT_FIELDS
    )
    compatibility = local_values.get("originate_compatible")
    if compatibility is not None and type(compatibility) is not bool:
        raise EnvironmentSetupError(
            "ORIGINATE_COMPATIBLE 只能为 True、False 或 None。"
        )
    settings["originate_compatible"] = compatibility
    if len({settings[field] for field in REQUIRED_IPV4_FIELDS}) != len(
        REQUIRED_IPV4_FIELDS
    ):
        raise EnvironmentSetupError(
            "本地硬件参数无效：主源、第二源、设备和广播地址必须互不相同。"
        )
    settings.update(
        command_timeout_seconds=5,
        sync_timeout_seconds=8,
        poll_interval_seconds=0.5,
    )
    return settings


def load_hardware_settings(config_path=None):
    return validate_settings(
        load_local_settings(
            config_path, fields=(*ENVIRONMENT_FIELDS, *OPTIONAL_FIELDS)
        )
    )
