"""验证串口提示符和语法错误后的编辑行清理，串口使用模拟。"""

import unittest
from unittest.mock import Mock, call, patch

import serial

from libraries.device.console import SwitchConsole, parse_prompt
from libraries.errors import CommunicationError
from unit_tests.scenario_fakes import FakeClock


class PromptTests(unittest.TestCase):
    def test_prompt_stars_views_and_divider(self):
        for prompt_text in (
            "ROOT#",
            "ROOT*#",
            "ROOT#*",
            "*ROOT#",
            "device-1*(config)#",
            "ROOT(config)*#",
        ):
            with self.subTest(prompt_text=prompt_text):
                self.assertIsNotNone(parse_prompt(prompt_text))
        self.assertEqual(parse_prompt("ROOT(config)#")["view"], "config")
        self.assertIsNone(
            parse_prompt(
                (
                    "########################################"
                    "###############################"
                )
            )
        )
        self.assertIsNone(parse_prompt("output ends with #"))


class ConsoleViewTests(unittest.TestCase):
    """保护残留 debug 视图的连接、切换确认及普通用户视图边界。"""

    def setUp(self):
        credentials_patch = patch(
            "libraries.device.console.read_credentials", return_value=("", "")
        )
        credentials_patch.start()
        self.addCleanup(credentials_patch.stop)

    def make_console(self, responses):
        connection = Mock(in_waiting=0)
        connection.read.side_effect = [
            bytes((character,))
            for response in responses
            for character in response.encode("ascii")
        ]
        serial_patch = patch(
            "libraries.device.console.serial.Serial", return_value=connection
        )
        serial_patch.start()
        self.addCleanup(serial_patch.stop)
        console = SwitchConsole("unused")
        self.addCleanup(console.close)
        return console, connection

    def test_debug_prompt_is_distinct_from_execution_and_user_views(self):
        for prompt_text in ("debug>", "debug*>"):
            with self.subTest(prompt_text=prompt_text):
                prompt = parse_prompt(prompt_text)
                self.assertEqual(prompt["view"], "debug")
                self.assertFalse(prompt["privileged"])
        self.assertEqual(parse_prompt("switch>")["view"], "exec")
        self.assertFalse(parse_prompt("switch>")["privileged"])
        self.assertEqual(parse_prompt("debug#")["view"], "exec")

    def test_open_from_debug_returns_to_execution_before_query(self):
        console, connection = self.make_console(
            ("debug>", "top\r\nROOT#", "show version\r\nversion data\r\nROOT#")
        )
        self.assertIs(console.open(), console)
        console.execution_view()
        self.assertIn("version data", console.query("show version"))
        self.assertEqual(console.current_prompt["view"], "exec")
        self.assertTrue(console.current_prompt["privileged"])
        self.assertEqual(
            connection.write.call_args_list,
            [call(b"\x15\r"), call(b"\x15top\r"), call(b"\x15show version\r")],
        )

    def test_open_fails_and_closes_if_top_does_not_reach_privileged_execution(
        self,
    ):
        for response_prompt in ("debug>", "ROOT>", "ROOT(config)#"):
            with self.subTest(response_prompt=response_prompt):
                console, connection = self.make_console(
                    ("debug>", "top\r\n" + response_prompt)
                )
                with self.assertRaisesRegex(RuntimeError, "无法进入执行视图"):
                    console.open()
                connection.close.assert_called_once()
                self.assertIsNone(console.connection)
                self.assertEqual(
                    connection.write.call_args_list,
                    [call(b"\x15\r"), call(b"\x15top\r")],
                )

    def test_debug_can_enter_configuration_directly_and_query_with_do(self):
        console, connection = self.make_console(
            (
                "configure terminal\r\nROOT(config)#",
                "do show version\r\nversion data\r\nROOT(config)#",
            )
        )
        console.connection = connection
        console.current_prompt = parse_prompt("debug>")
        console.configuration_view()
        self.assertEqual(console.current_prompt["view"], "config")
        self.assertIn("version data", console.query("show version"))
        self.assertEqual(
            connection.write.call_args_list,
            [
                call(b"\x15configure terminal\r"),
                call(b"\x15do show version\r"),
            ],
        )

    def test_configuration_switch_must_observe_configuration_prompt(self):
        console, connection = self.make_console(
            ("configure terminal\r\ndebug>",)
        )
        console.connection = connection
        console.current_prompt = parse_prompt("debug>")
        with self.assertRaisesRegex(RuntimeError, "无法进入配置视图"):
            console.configuration_view()

    def test_open_rejects_ordinary_user_prompt_without_sending_top(self):
        console, connection = self.make_console(("switch>",))
        with self.assertRaisesRegex(RuntimeError, "未进入已授权的特权 CLI"):
            console.open()
        self.assertEqual(connection.write.call_args_list, [call(b"\x15\r")])
        connection.close.assert_called_once()


class ConsoleEditingTests(unittest.TestCase):
    @patch(
        "libraries.device.console.read_credentials",
        return_value=("fixtureUser", "fixtureSecret"),
    )
    def test_timeout_keeps_redacted_partial_response(
        self,
        read_credentials,
    ):
        """只收到半份响应时，超时仍须保留脱敏证据且不污染下一条命令。"""
        clock = FakeClock()
        clock.install(self, "libraries.device.console")
        recorder = Mock()
        console = SwitchConsole(
            "unused",
            timeout_seconds=0.1,
            recorder=recorder,
        )
        console.current_prompt = parse_prompt("ROOT#")
        connection = Mock(in_waiting=100)
        partial = iter([b"partial fixtureUser fixtureSecret", b"", b""])

        def read(size):
            clock.sleep(0.04)
            return next(partial, b"")

        connection.read.side_effect = read
        console.connection = connection
        with self.assertRaises(TimeoutError):
            console.execute("show sntp")
        event = recorder.call_args.args[0]
        self.assertEqual(event["command"], "show sntp")
        self.assertFalse(event["completed"])
        self.assertEqual(event["error_type"], "TimeoutError")
        self.assertIn("partial", event["output"])
        self.assertNotIn("fixtureUser", str(event))
        self.assertNotIn("fixtureSecret", str(event))
        self.assertGreaterEqual(event["duration_seconds"], 0.1)
        with patch.object(console, "_receive", return_value="ROOT#"):
            console.execute("show clock")
        self.assertEqual(recorder.call_args.args[0]["output"], "ROOT#")
        self.assertTrue(recorder.call_args.args[0]["completed"])

    @patch("libraries.device.console.read_credentials", return_value=("", ""))
    def test_disconnected_serial_records_environment_failure(
        self,
        read_credentials,
    ):
        """写串口时断开属于环境错误，命令证据也不能丢失。"""
        recorder = Mock()
        console = SwitchConsole("unused", recorder=recorder)
        console.connection = Mock()
        console.connection.write.side_effect = serial.SerialException("断开")
        console.current_prompt = parse_prompt("ROOT#")
        with self.assertRaises(CommunicationError):
            console.execute("show sntp")
        event = recorder.call_args.args[0]
        self.assertEqual(event["command"], "show sntp")
        self.assertEqual(event["error_type"], "SerialException")

    @patch("libraries.device.console.read_credentials", return_value=("", ""))
    def test_command_after_syntax_error_clears_retained_input(
        self, read_credentials
    ):
        class EditingConnection:
            def __init__(self):
                self.edit_line = bytearray()
                self.pending_bytes = bytearray()

            @property
            def in_waiting(self):
                return len(self.pending_bytes)

            def write(self, payload):
                for character in payload:
                    if character == 0x15:
                        self.edit_line.clear()
                    elif character == 13:
                        command_text = self.edit_line.decode("ascii")
                        if command_text == "do show sntp":
                            response_text = (
                                "do show sntp\n"
                                "[SNTP Client] disable\n"
                                "ROOT(config)*#"
                            )
                            self.edit_line.clear()
                        elif not command_text:
                            response_text = "\r\nROOT(config)*#"
                        else:
                            response_text = command_text + (
                                "\n"
                                "Syntax error: Illegal parameter\n"
                                "ROOT(config)*# " + command_text + "\x07"
                            )
                        self.pending_bytes.extend(
                            response_text.encode("ascii")
                        )
                    else:
                        self.edit_line.append(character)

            def read(self, size):
                returned_bytes = bytes(self.pending_bytes[:size])
                del self.pending_bytes[:size]
                return returned_bytes

        console = SwitchConsole("unused")
        console.connection = EditingConnection()
        console.current_prompt = parse_prompt("ROOT(config)*#")
        console.execute("sntp client request-interval 0", expect_error=True)
        output_text = console.query("show sntp")
        self.assertIn("[SNTP Client] disable", output_text)


class ConsoleOrderingTests(unittest.TestCase):
    """保护滞留回显与提示符导致的提前完成和命令串扰。"""

    class ScriptedConnection:
        def __init__(self, responses, stale=""):
            self.pending = bytearray(stale.encode("ascii"))
            self.responses = responses

        @property
        def in_waiting(self):
            return len(self.pending)

        def write(self, payload):
            text = payload.decode("ascii").replace("\x15", "")
            command_text = text.split("\r")[0]
            if command_text:
                self.pending.extend(
                    self.responses[command_text].encode("ascii")
                )

        def read(self, size):
            returned_bytes = bytes(self.pending[:size])
            del self.pending[:size]
            return returned_bytes

    def make_console(self, responses, stale):
        credentials_patch = patch(
            "libraries.device.console.read_credentials", return_value=("", "")
        )
        credentials_patch.start()
        self.addCleanup(credentials_patch.stop)
        console = SwitchConsole("unused")
        console.connection = self.ScriptedConnection(responses, stale)
        console.current_prompt = parse_prompt("ROOT#")
        return console

    def test_stale_prompt_does_not_end_the_next_command(self):
        console = self.make_console(
            {"show version": "show version\nversion data\nROOT#"},
            stale="ROOT#\r\n",
        )
        output_text = console.execute("show version")
        self.assertIn("version data", output_text)

    def test_stale_error_text_is_kept_but_not_treated_as_device_error(self):
        console = self.make_console(
            {"show version": "show version\nversion data\nROOT#"},
            stale="Syntax error: Illegal parameter\r\nROOT#\r\n",
        )
        output_text = console.execute("show version")
        self.assertIn("version data", output_text)
        self.assertIn("Syntax error", output_text)


class ConsolePromptOrderingTests(unittest.TestCase):
    """提示符只在本次命令回显之后出现才算本次命令结束。"""

    def test_prompt_before_echo_keeps_waiting(self):
        console = SwitchConsole("unused")
        console.current_prompt = parse_prompt("ROOT#")
        self.assertFalse(
            console._prompt_ready(
                parse_prompt("ROOT#"),
                "ROOT#\r\n",
                "show version",
            )
        )
        self.assertTrue(
            console._prompt_ready(
                parse_prompt("ROOT#"),
                "show version\r\nROOT#\r\n",
                "show version",
            )
        )
