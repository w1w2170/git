"""中科交换机共用的项目路径、串口参数与固定凭据。"""

import json
from pathlib import Path

from libraries.errors import EnvironmentSetupError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONSOLE_BAUD_RATE = 115200
CONSOLE_ENCODING = "utf-8"
DEVICE_UTC_OFFSET_HOURS = 8


def read_credentials():
    """只读取仓库内的固定配置，错误信息不包含凭据值。"""
    credentials_path = PROJECT_ROOT / "config/consoleCredentials.json"
    try:
        credentials_data = json.loads(
            credentials_path.read_text(encoding="utf-8-sig")
        )
    except (OSError, UnicodeError, ValueError):
        raise EnvironmentSetupError(
            (
                "无法读取 config/consoleCredentials.json"
                "，请确认文件存在且为有效 UTF-8 JSON。"
            )
        ) from None
    if not isinstance(credentials_data, dict):
        raise EnvironmentSetupError(
            (
                "config/consoleCredentials.json 必须是包"
                "含 username 和 password 的 JSON 对象。"
            )
        )
    for field_name in ("username", "password"):
        field_value = credentials_data.get(field_name)
        if (
            not isinstance(field_value, str)
            or not field_value.strip()
            or "\r" in field_value
            or "\n" in field_value
        ):
            raise EnvironmentSetupError(
                f"config/consoleCredentials.json 的 {field_name} "
                "必须是非空且不含换行的字符串。"
            )
    return credentials_data["username"], credentials_data["password"]


def require_credentials():
    """在连接交换机前检查固定凭据。"""
    read_credentials()
