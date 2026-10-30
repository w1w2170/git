"""验证现场参数加载时的源地址和固定参数边界。

只需设备地址和测试电脑主源的场景不应因缺少其他字段而失败；
缺失或无效的源地址须报错，个人现场文件不得覆盖固定参数或传入凭据。
"""

import tempfile
import unittest
from pathlib import Path

from libraries.errors import EnvironmentSetupError
from libraries.lab_settings import load_local_settings, validate_environment


class LabSettingsTests(unittest.TestCase):
    def test_single_source_protocol_needs_no_sntp_fields_or_console(self):
        """只需主源的协议可独立加载；现场文件不能覆盖固定串口设置。"""
        with tempfile.TemporaryDirectory() as directory_name:
            config_path = Path(directory_name) / "lab_local.py"
            config_path.write_text(
                'DEVICE_IP = "192.0.2.254"\n'
                'SOURCE_IP = "192.0.2.10"\n'
                'SECONDARY_SOURCE_IP = "尚未配置"\n'
                'USERNAME = "fixtureUser"\n'
                'PASSWORD = "fixturePassword"\n'
                "BAUD_RATE = 9600\n"
                "ORIGINATE_COMPATIBLE = False\n",
                encoding="utf-8",
            )
            fields = ("device_ip", "source_ip")
            values = load_local_settings(config_path, fields=fields)
            settings = validate_environment(values, required_fields=fields)
        self.assertEqual(
            values,
            dict(device_ip="192.0.2.254", source_ip="192.0.2.10"),
        )
        self.assertEqual(settings["source_ip"], "192.0.2.10")
        self.assertEqual(settings["baud_rate"], 115200)
        for field in (
            "serial_port",
            "secondary_source_ip",
            "broadcast_address",
            "originate_compatible",
            "username",
            "password",
        ):
            self.assertNotIn(field, settings)

    def test_missing_or_invalid_source_cannot_fall_back_to_system_routing(
        self,
    ):
        """缺失或不可用的发送源必须失败，避免使用系统自动选择的地址。"""
        for source_ip in (None, "", "invalid", "0.0.0.0", "224.0.0.1"):
            with self.subTest(source_ip=source_ip):
                with self.assertRaisesRegex(
                    EnvironmentSetupError, "source_ip"
                ):
                    validate_environment(
                        dict(source_ip=source_ip),
                        required_fields=("source_ip",),
                    )
