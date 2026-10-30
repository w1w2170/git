"""验证现场参数、通信基线和准备阶段的失败边界。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from libraries.errors import CleanupError, EnvironmentSetupError
from libraries.sntp.library import SntpLibrary
from libraries.sntp.rig import HardwareRig
from libraries.sntp.settings import load_hardware_settings, validate_settings


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.settings = load_hardware_settings(
            Path(__file__).resolve().parents[1] / "config/lab_example.py"
        )

    @patch("libraries.sntp.rig.SwitchConsole")
    @patch("libraries.sntp.rig.socket.socket")
    def test_missing_secondary_does_not_open_socket_console_or_stop_service(
        self, socket_type, console_type
    ):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig(
                dict(self.settings, secondary_source_ip=None), directory_name
            )
            rig.service_guard = Mock()
            with self.assertRaisesRegex(
                EnvironmentSetupError, "secondary_source_ip"
            ):
                rig.open()
            console_type.assert_not_called()
            socket_type.assert_not_called()
            rig.service_guard.prepare.assert_not_called()

    @patch("libraries.sntp.rig.require_credentials")
    @patch("libraries.sntp.rig.SwitchConsole")
    def test_unassigned_secondary_fails_before_service_and_console(
        self, console_type, require_credentials
    ):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig(self.settings, directory_name)
            rig.service_guard = Mock()
            rig.check_bindings = Mock(
                side_effect=EnvironmentSetupError("第二源无法绑定")
            )
            with self.assertRaisesRegex(
                EnvironmentSetupError, "第二源无法绑定"
            ):
                rig.open()
            console_type.assert_not_called()
            rig.service_guard.prepare.assert_not_called()

    @patch("libraries.sntp.rig.require_credentials")
    @patch("libraries.sntp.rig.SwitchConsole")
    def test_busy_port_restores_service_without_console_open(
        self, console_type, require_credentials
    ):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig(self.settings, directory_name)
            rig.service_guard = Mock()
            rig.check_bindings = Mock(
                side_effect=[
                    None,
                    EnvironmentSetupError("第二源 UDP 123 无法绑定"),
                ]
            )
            with self.assertRaisesRegex(EnvironmentSetupError, "UDP 123"):
                rig.open()
            rig.service_guard.prepare.assert_called_once()
            rig.service_guard.restore.assert_called_once()
            console_type.assert_not_called()

    @patch("libraries.sntp.library.ScenarioRig")
    def test_suite_preparation_requires_baseline_and_restoration(
        self, rig_type
    ):
        with tempfile.TemporaryDirectory() as directory_name:
            keyword_library = SntpLibrary()
            variables = dict(
                self.settings,
                hardware_enabled=True,
                **{"OUTPUT DIR": directory_name},
            )
            keyword_library.variable = lambda name, default=None: (
                variables.get(name, default)
            )
            rig = rig_type.return_value
            rig.recorder.output_root = Path(directory_name)
            rig.restore.return_value = []
            keyword_library.prepare_hardware()
            rig.baseline.assert_called_once_with()
            rig.restore.assert_called_once_with()
            rig.close.return_value = []
            keyword_library.close_hardware()
            rig.restore.return_value = ["原配置恢复失败"]
            with self.assertRaisesRegex(CleanupError, "原配置恢复失败"):
                keyword_library.prepare_hardware()


class HardwareParameterTests(unittest.TestCase):
    @patch("libraries.sntp.rig.SwitchConsole")
    def test_invalid_hardware_parameters_never_open_console(
        self, console_type
    ):
        base_settings = dict(
            source_ip="192.168.2.10",
            secondary_source_ip="192.168.2.11",
            device_ip="192.168.2.254",
            broadcast_address="192.168.2.255",
            serial_port="unused",
        )
        invalid_settings = (
            dict(source_ip=None),
            dict(source_ip="invalid"),
            dict(device_ip="192.168.2.10"),
            dict(secondary_source_ip=None),
            dict(secondary_source_ip="192.168.2.10"),
            dict(broadcast_address=None),
            dict(broadcast_address="invalid"),
        )
        with tempfile.TemporaryDirectory() as directory_name:
            for overrides in invalid_settings:
                with self.subTest(overrides=overrides):
                    rig = HardwareRig(
                        dict(base_settings, **overrides), directory_name
                    )
                    with self.assertRaises(EnvironmentSetupError):
                        rig.open()
            console_type.assert_not_called()

        fixed_settings = validate_settings(
            dict(base_settings, server_port=124, command_timeout_seconds=100)
        )
        self.assertNotIn("server_port", fixed_settings)
        self.assertEqual(fixed_settings["command_timeout_seconds"], 5)
