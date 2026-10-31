"""回放拒绝命令的分批响应，验证恢复、证据归属及失败后的停止。"""

import unittest
from collections import deque
from unittest.mock import Mock, patch

from libraries.device.console import SwitchConsole, parse_prompt
from libraries.errors import CommunicationError, DeviceCommandError
from unit_tests.scenario_fakes import FakeClock

COMMAND = "sntp client request-interval 0"
PROMPT = b"ROOT(config)#"
ERROR_PREFIX = COMMAND.encode() + b"\nSyntax error: Illegal parameter\n"
EDIT_TAIL = b" " + COMMAND.encode() + b"\x07"
ERROR_RESPONSE = ERROR_PREFIX + PROMPT + EDIT_TAIL


class EditingConnection:
    """按指定读取边界交付字节，真实维护编辑行，空片段模拟迟到。"""

    def __init__(self, clock, response_chunks, recovery_chunks):
        self.clock = clock
        self.response_chunks = response_chunks
        self.recovery_chunks = recovery_chunks
        self.pending = deque()
        self.edit_line = bytearray()
        self.commands = []
        self.writes = []

    @property
    def in_waiting(self):
        return len(self.pending[0]) if self.pending else 0

    def read(self, size):
        if not self.pending or not self.pending[0]:
            if self.pending:
                self.pending.popleft()
            self.clock.sleep(0.03)
            return b""
        self.clock.sleep(0.001)
        result = self.pending[0][:size]
        self.pending[0] = self.pending[0][size:]
        if not self.pending[0]:
            self.pending.popleft()
        return result

    def write(self, payload):
        self.writes.append(payload)
        for character in payload:
            if character == 0x15:
                self.edit_line.clear()
            elif character == 13:
                command = self.edit_line.decode()
                self.commands.append(command)
                if command == COMMAND:
                    self.pending.extend(self.response_chunks)
                elif not command:
                    self.pending.extend(self.recovery_chunks)
                elif command == "do show protocol":
                    self.pending.extend(self.response_chunks)
                    self.edit_line.clear()
                elif command == "do show sntp":
                    self.pending.append(
                        b"do show sntp\n[SNTP Client] disable\n" + PROMPT
                    )
                    self.edit_line.clear()
                else:
                    raise AssertionError("设备收到重复或拼接后的命令。")
            else:
                self.edit_line.append(character)


class ConsoleRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.clock.install(self, "libraries.device.console")
        credentials_patch = patch(
            "libraries.device.console.read_credentials",
            return_value=("fixtureUser", "fixtureSecret"),
        )
        credentials_patch.start()
        self.addCleanup(credentials_patch.stop)

    def make_console(self, chunks, recovery_chunks=(b"\r\n" + PROMPT,)):
        recorder = Mock()
        console = SwitchConsole("unused", timeout_seconds=1, recorder=recorder)
        console.current_prompt = parse_prompt("ROOT(config)*#")
        connection = EditingConnection(self.clock, chunks, recovery_chunks)
        console.connection = connection
        return console, connection, recorder

    def test_rejection_and_next_query_are_independent_of_read_boundaries(self):
        """CONSOLE-01/02：不同分批均恢复，迟到尾部不得进入下一次查询。"""
        prefix = ERROR_PREFIX + PROMPT
        partitions = {
            "整段": [ERROR_RESPONSE],
            "提示符后迟到": [prefix, b"", b"", EDIT_TAIL],
            "响铃单独到达": [ERROR_RESPONSE[:-1], b"", b"\x07"],
            "逐字节": [bytes((value,)) for value in ERROR_RESPONSE],
            "无响铃": [ERROR_RESPONSE[:-1]],
            "独立提示符": [prefix],
        }
        for name, chunks in partitions.items():
            with self.subTest(name=name):
                console, connection, recorder = self.make_console(chunks)
                output = console.execute(COMMAND, expect_error=True)
                self.assertIn(b"".join(chunks).decode(), output)
                event = recorder.call_args.args[0]
                self.assertEqual(event["output"], output)
                self.assertEqual(event["prompt_recovery"], "passed")
                self.assertTrue(event["completed"])
                self.assertEqual(connection.commands, [COMMAND, ""])
                query_output = console.query("show sntp")
                self.assertIn("[SNTP Client] disable", query_output)
                self.assertNotIn(COMMAND, query_output)
                self.assertNotIn("\x07", query_output)
                self.assertEqual(
                    connection.commands, [COMMAND, "", "do show sntp"]
                )
                self.assertFalse(connection.pending)

    def test_unexpected_rejection_is_raised_after_recovery(self):
        """CONSOLE-04：恢复不能吞掉非预期的设备拒绝。"""
        console, connection, recorder = self.make_console([ERROR_RESPONSE])
        with self.assertRaises(DeviceCommandError):
            console.execute(COMMAND)
        self.assertEqual(connection.commands, [COMMAND, ""])
        event = recorder.call_args.args[0]
        self.assertEqual(event["prompt_recovery"], "passed")
        self.assertEqual(event["error_type"], "DeviceCommandError")
        self.assertFalse(event["completed"])
        self.assertIn("[SNTP Client] disable", console.query("show sntp"))

    def test_waits_for_fragmented_fresh_prompt_after_delayed_edit_tail(self):
        """CONSOLE-02/05：旧尾部及恢复换行逐段到达，不能提前返回。"""
        console, connection, recorder = self.make_console(
            [ERROR_PREFIX + PROMPT, b"", EDIT_TAIL],
            [b"", b"\r", b"\n"] + [bytes((value,)) for value in PROMPT],
        )
        output = console.execute(COMMAND, expect_error=True)
        self.assertIn(ERROR_RESPONSE.decode(), output)
        self.assertTrue(output.endswith("\n" + PROMPT.decode()))
        self.assertEqual(connection.commands, [COMMAND, ""])
        self.assertFalse(connection.pending)
        self.assertEqual(
            recorder.call_args.args[0]["prompt_recovery"], "passed"
        )

    def test_error_requires_current_prompt_and_matching_retained_command(self):
        """CONSOLE-03：未知会话、正文及其他命令均不能触发空行恢复。"""
        for tail in (
            b"OTHER(config)#",
            b"ROOT#",
            PROMPT + b" another command\x07",
            b"output ends with #",
        ):
            with self.subTest(tail=tail):
                console, connection, recorder = self.make_console(
                    [ERROR_PREFIX + tail]
                )
                with self.assertRaises(CommunicationError):
                    console.execute(COMMAND, expect_error=True)
                self.assertEqual(connection.commands, [COMMAND])
                self.assertFalse(recorder.call_args.args[0]["completed"])

    def test_normal_query_does_not_trigger_recovery(self):
        """CONSOLE-03：正常查询沿用独立提示符，不因正文中的井号恢复。"""
        console, connection, recorder = self.make_console([])
        connection.pending.append(b"description ends with #\n")
        self.assertIn("[SNTP Client] disable", console.query("show sntp"))
        self.assertEqual(connection.commands, ["do show sntp"])
        self.assertNotIn("prompt_recovery", recorder.call_args.args[0])

    def test_fragmented_counter_name_does_not_trigger_recovery(self):
        """CONSOLE-03：计数器名称在错误词后分批，不能误恢复或封锁查询。"""
        console, connection, recorder = self.make_console(
            [b"do show protocol\r\nInvalid", b"SmacPktRx: 0\r\n" + PROMPT],
            recovery_chunks=(),
        )
        output = console.query("show protocol")
        self.assertEqual(
            output, "do show protocol\nInvalidSmacPktRx: 0\n" + PROMPT.decode()
        )
        event = recorder.call_args.args[0]
        self.assertEqual(event["output"], output)
        self.assertTrue(event["completed"])
        self.assertNotIn("prompt_recovery", event)
        self.assertFalse(console.prompt_recovery_failed)
        self.assertIn("[SNTP Client] disable", console.query("show sntp"))
        self.assertEqual(
            connection.commands, ["do show protocol", "do show sntp"]
        )
        self.assertFalse(connection.pending)

    def test_recovery_needs_fresh_line_and_prompt_within_original_budget(self):
        """CONSOLE-05：旧提示符不能充当恢复证据，失败后不再发送命令。"""
        for recovery_chunks in (
            (),
            (PROMPT,),
            (PROMPT + b"\r\n",),
            (b"\r\nROOT#",),
            (b"fixtureUser fixtureSecret",),
        ):
            with self.subTest(recovery_chunks=recovery_chunks):
                console, connection, recorder = self.make_console(
                    [b""] * 25 + [ERROR_RESPONSE], recovery_chunks
                )
                started = self.clock.monotonic()
                with self.assertRaises(CommunicationError):
                    console.execute(COMMAND, expect_error=True)
                elapsed = self.clock.monotonic() - started
                self.assertGreaterEqual(elapsed, 1)
                self.assertLess(elapsed, 1.04)
                self.assertEqual(connection.commands, [COMMAND, ""])
                event = recorder.call_args.args[0]
                self.assertIn(ERROR_RESPONSE.decode(), event["output"])
                self.assertEqual(event["prompt_recovery"], "failed")
                self.assertEqual(event["error_type"], "CommunicationError")
                self.assertNotIn("fixtureUser", str(event))
                self.assertNotIn("fixtureSecret", str(event))
                with self.assertRaises(CommunicationError):
                    console.query("show sntp")
                self.assertEqual(connection.commands, [COMMAND, ""])
