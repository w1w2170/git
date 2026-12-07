"""验证统一串口凭据的唯一来源、错误处理与登录日志边界。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from libraries.device.console import SwitchConsole, parse_prompt
from libraries.device.settings import read_credentials, require_credentials
from libraries.errors import EnvironmentSetupError


class ConsoleCredentialTests(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.fixture_root = Path(temporary_directory.name)
        (self.fixture_root / "config").mkdir()
        self.credentials_path = (
            self.fixture_root / "config/consoleCredentials.json"
        )
        self.fixture_credentials = dict(
            username="fixtureUser", password="fixturePassword"
        )
        self.credentials_path.write_text(
            json.dumps(self.fixture_credentials), encoding="utf-8"
        )
        root_patch = patch(
            "libraries.device.settings.PROJECT_ROOT", self.fixture_root
        )
        root_patch.start()
        self.addCleanup(root_patch.stop)

    def test_repository_credentials_ignore_environment_overrides(self):
        with patch.dict(
            "os.environ",
            dict(
                DUT_USERNAME="environmentUser",
                DUT_PASSWORD="environmentPassword",
            ),
        ):
            self.assertEqual(
                read_credentials(), ("fixtureUser", "fixturePassword")
            )
            require_credentials()

    def test_missing_credentials_fail_before_serial_open(
        self,
    ):
        self.credentials_path.unlink()
        with patch.dict(
            "os.environ",
            dict(
                DUT_USERNAME="environmentUser",
                DUT_PASSWORD="environmentPassword",
            ),
        ):
            with patch(
                "libraries.device.console.serial.Serial"
            ) as serial_type:
                with self.assertRaisesRegex(
                    EnvironmentSetupError, "consoleCredentials.json"
                ):
                    SwitchConsole("unused").open()
                serial_type.assert_not_called()

    def test_malformed_json_and_invalid_encoding_do_not_expose_values(self):
        for raw_data in (b'{"password": "fixturePassword"', b"\xff"):
            with self.subTest(raw_data=raw_data):
                self.credentials_path.write_bytes(raw_data)
                with self.assertRaises(EnvironmentSetupError) as captured:
                    read_credentials()
                self.assertNotIn("fixturePassword", str(captured.exception))
                self.assertTrue(captured.exception.__suppress_context__)

    def test_missing_empty_and_multiline_fields_are_rejected_without_values(
        self,
    ):
        invalid_configs = [None, [], dict(username="fixtureUser")]
        for field_name in ("username", "password"):
            for field_value in (
                None,
                123,
                "",
                "   ",
                "fixturePassword\nnext",
                "fixturePassword\rnext",
            ):
                invalid_configs.append(
                    dict(self.fixture_credentials, **{field_name: field_value})
                )
        for config_data in invalid_configs:
            with self.subTest(config_data=config_data):
                self.credentials_path.write_text(
                    json.dumps(config_data), encoding="utf-8"
                )
                with self.assertRaises(EnvironmentSetupError) as captured:
                    read_credentials()
                self.assertNotIn("fixturePassword", str(captured.exception))

    def test_utf8_bom_and_special_characters_are_preserved(self):
        credentials_data = dict(
            username="测试用户", password='  fixture="密码"\\value  '
        )
        self.credentials_path.write_text(
            json.dumps(credentials_data, ensure_ascii=False),
            encoding="utf-8-sig",
        )
        self.assertEqual(
            read_credentials(),
            (credentials_data["username"], credentials_data["password"]),
        )

    def test_login_uses_shared_credentials_and_redacts_password(
        self,
    ):
        recorder = Mock()
        console = SwitchConsole("unused", recorder=recorder)
        responses = iter(
            ("login:", "Password:", "switch#", "fixturePassword\nswitch#")
        )

        def receive(
            deadline, allow_login=False, command_text=None, initial_bytes=b""
        ):
            output_text = next(responses)
            if output_text.endswith("switch#"):
                console.current_prompt = parse_prompt("switch#")
            return output_text

        with patch("libraries.device.console.serial.Serial") as serial_type:
            with patch.object(console, "_receive", side_effect=receive):
                try:
                    console.open()
                    serial_type.assert_called_once_with(
                        "unused", 115200, timeout=0.03, write_timeout=2
                    )
                    recorder.assert_not_called()
                    console.execute("show version")
                    write_calls = serial_type.return_value.write.call_args_list
                    writes = [call.args[0] for call in write_calls]
                    self.assertIn(b"fixtureUser\r", writes)
                    self.assertIn(b"fixturePassword\r", writes)
                    recorder.assert_called_once()
                    self.assertNotIn(
                        "fixturePassword", recorder.call_args.args[0]["output"]
                    )
                    self.assertIn(
                        "[已隐藏]", recorder.call_args.args[0]["output"]
                    )
                finally:
                    console.close()
