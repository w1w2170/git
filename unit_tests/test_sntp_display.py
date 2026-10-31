"""新旧显示格式、隐藏周期恢复及广播修改未生效的回归检查。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from libraries.errors import CleanupError
from libraries.sntp.expectations import get_sntp_expectations
from libraries.sntp.product import parse_sntp_status, snapshot_configuration
from libraries.sntp.rig import HardwareRig
from libraries.sntp.scenarios import ScenarioRig

FIXTURE_ROOT = Path(__file__).parent / "fixtures"
BROADCAST_OUTPUT = (
    FIXTURE_ROOT / "productSntpBroadcastDisabled.txt"
).read_text(encoding="utf-8")
LEGACY_BROADCAST_OUTPUT = BROADCAST_OUTPUT.replace(
    "Receive timeout threshold", "Receive timeout"
)
UNICAST_OUTPUT = (FIXTURE_ROOT / "productSntpDisabled.txt").read_text(
    encoding="utf-8"
)
RUNTIME_FIELDS = (
    "\n"
    "Time Source: sntp\n"
    "Sntp state: sync\n"
    "g_sntpOpeStatus: local system clock synchronized\n"
)


class DisplayConsole:
    """按当前模式提供独立样例；保留隐藏周期以检查真实配置恢复。"""

    def __init__(self, mode="broadcast", client_enabled=False):
        self.configuration = dict(
            snapshot_configuration(parse_sntp_status(UNICAST_OUTPUT)),
            mode=mode,
            client_enabled=client_enabled,
            interval_seconds=137,
        )
        self.commands = []
        self.ignored_commands = set()
        self.receive_timeout_seconds = 6

    def configuration_view(self):
        pass

    def execution_view(self):
        pass

    def configure(self, command_texts):
        for command_text in command_texts:
            self.execute(command_text)

    def execute(self, command_text, expect_error=False):
        self.commands.append(command_text)
        if command_text in self.ignored_commands:
            return ""
        if command_text == "no sntp client mode":
            self.configuration["mode"] = "unicast"
        elif command_text == "no sntp client server-ip":
            self.configuration["server_ip"] = "192.168.2.3"
        elif command_text == "no sntp client request-interval":
            self.configuration["interval_seconds"] = 60
        elif command_text.startswith("sntp client mode "):
            self.configuration["mode"] = command_text.split()[-1]
        elif command_text.startswith("sntp client server-ip "):
            self.configuration["server_ip"] = command_text.split()[-1]
        elif command_text.startswith("sntp client request-interval "):
            self.configuration["interval_seconds"] = int(
                command_text.split()[-1]
            )
        else:
            command_fields = {
                "sntp client enable": "client_enabled",
                "no sntp client enable": "client_enabled",
                "sntp client tssm": "client_tssm",
                "sntp server tssm": "server_tssm",
                "sntp client stratum": "stratum_check",
                "sntp server": "server_enabled",
            }
            for prefix_text, field_name in command_fields.items():
                if command_text == prefix_text or command_text.startswith(
                    prefix_text + " "
                ):
                    self.configuration[field_name] = command_text.endswith(
                        "enable"
                    ) and not command_text.startswith("no ")
                    break
            else:
                raise AssertionError(f"未适配的模拟命令：{command_text}")
        return ""

    def query(self, command_text, timeout_seconds=None):
        if command_text != "show sntp":
            raise AssertionError(f"未适配的模拟查询：{command_text}")
        configuration = self.configuration
        output_text = (
            BROADCAST_OUTPUT
            if configuration["mode"] == "broadcast"
            else UNICAST_OUTPUT
        )
        replacements = {
            "192.168.2.3": configuration["server_ip"],
            "60(S)": f"{configuration['interval_seconds']}(S)",
            "96(S)": f"{self.receive_timeout_seconds}(S)",
        }
        for section_name, field_name in (
            ("Client", "client_enabled"),
            ("Server", "server_enabled"),
        ):
            if configuration[field_name]:
                replacements[f"[SNTP {section_name}] disable"] = (
                    f"[SNTP {section_name}] enable"
                )
        for cli_name, field_name, original_flag in (
            ("Client TSSM           ", "client_tssm", "N"),
            ("Server TSSM           ", "server_tssm", "Y"),
            ("Client Stratum        ", "stratum_check", "N"),
        ):
            replacements[f"{cli_name}: {original_flag}"] = (
                f"{cli_name}: {'Y' if configuration[field_name] else 'N'}"
            )
        for old_text, new_text in replacements.items():
            output_text = output_text.replace(old_text, new_text)
        if configuration["client_enabled"]:
            output_text += RUNTIME_FIELDS
        return output_text


class DisplayRegressionTests(unittest.TestCase):
    def test_legacy_broadcast_timeout_has_same_status(self):
        """旧版字段必须可读，避免广播场景在状态解析阶段中断。"""
        status_data = parse_sntp_status(LEGACY_BROADCAST_OUTPUT)
        self.assertEqual(status_data["receive_timeout_seconds"], 96)
        self.assertEqual(status_data, parse_sntp_status(BROADCAST_OUTPUT))

    def test_broadcast_timeout_aliases_cannot_coexist(self):
        """补足同名重复检查，禁止新旧名称并存时静默选择一个值。"""
        for legacy_seconds in (96, 3):
            with self.subTest(legacy_seconds=legacy_seconds):
                output_text = (
                    BROADCAST_OUTPUT
                    + f"\nReceive timeout: {legacy_seconds}(S)\n"
                )
                with self.assertRaisesRegex(ValueError, "Receive timeout"):
                    parse_sntp_status(output_text)

    def test_mode_specific_required_fields_remain_strict(self):
        for output_text, field_name in (
            (UNICAST_OUTPUT, "Unicast Poll Interval"),
            (UNICAST_OUTPUT, "delta"),
            (BROADCAST_OUTPUT, "Receive timeout threshold"),
            (LEGACY_BROADCAST_OUTPUT, "Receive timeout"),
        ):
            field_line = next(
                line_text
                for line_text in output_text.splitlines()
                if line_text.startswith(field_name)
            )
            for replacement in ("", field_line + "\n" + field_line):
                with self.subTest(field=field_name, replacement=replacement):
                    with self.assertRaisesRegex(ValueError, field_name):
                        parse_sntp_status(
                            output_text.replace(field_line, replacement)
                        )

    def test_enabled_broadcast_has_runtime_without_unicast_fields(self):
        status_data = parse_sntp_status(
            BROADCAST_OUTPUT.replace(
                "[SNTP Client] disable", "[SNTP Client] enable"
            )
            + RUNTIME_FIELDS
        )
        self.assertEqual(status_data["state"], "sync")
        self.assertIsNone(status_data["interval_seconds"])
        self.assertIsNone(status_data["delta_ms"])
        with self.assertRaisesRegex(ValueError, "单播周期"):
            snapshot_configuration(status_data)

    def test_broadcast_snapshot_and_restore_keep_nondefault_hidden_interval(
        self,
    ):
        for client_enabled in (False, True):
            with (
                self.subTest(client_enabled=client_enabled),
                tempfile.TemporaryDirectory() as directory_name,
            ):
                rig = HardwareRig({}, directory_name)
                rig.console = DisplayConsole(client_enabled=client_enabled)
                original_configuration = dict(rig.console.configuration)
                rig.original_configuration = (
                    rig.read_configuration_with_temporary_mode()
                )
                self.assertEqual(
                    rig.original_configuration, original_configuration
                )
                self.assertEqual(
                    rig.console.configuration, original_configuration
                )
                rig.console.configure(
                    [
                        "no sntp client enable",
                        "sntp client mode unicast",
                        "sntp client request-interval 2",
                    ]
                )
                rig.configuration_touched = True
                self.assertEqual(rig.restore(), [])
                self.assertEqual(
                    rig.console.configuration, original_configuration
                )
                self.assertFalse(rig.configuration_touched)

    def test_snapshot_query_failure_still_restores_mode_and_client(self):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig({}, directory_name)
            rig.console = DisplayConsole(client_enabled=True)
            original_configuration = dict(rig.console.configuration)
            query = rig.console.query

            def fail_unicast_query(*args, **kwargs):
                if rig.console.configuration["mode"] == "unicast":
                    raise TimeoutError("单播查询失败")
                return query(*args, **kwargs)

            rig.console.query = fail_unicast_query
            with self.assertRaisesRegex(TimeoutError, "单播查询失败"):
                rig.read_configuration_with_temporary_mode()
            self.assertEqual(rig.console.configuration, original_configuration)

    def test_broadcast_restore_rejects_hidden_period_not_restored(self):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig({}, directory_name)
            rig.console = DisplayConsole()
            rig.original_configuration = (
                rig.read_configuration_with_temporary_mode()
            )
            rig.console.configure(["sntp client request-interval 2"])
            rig.console.ignored_commands.add(
                "sntp client request-interval 137"
            )
            rig.configuration_touched = True
            errors = rig.restore()
            self.assertTrue(any("恢复回读不符" in error for error in errors))
            self.assertTrue(rig.configuration_touched)

    @patch("libraries.sntp.rig.require_credentials")
    @patch("libraries.sntp.rig.SntpSource")
    @patch("libraries.sntp.rig.SwitchConsole")
    def test_broadcast_startup_saves_hidden_period_before_starting_source(
        self, console_type, source_type, require_credentials
    ):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig(
                dict(
                    serial_port="unused",
                    source_ip="192.168.2.10",
                    secondary_source_ip="192.168.2.11",
                    device_ip="192.168.2.254",
                    broadcast_address="192.168.2.255",
                ),
                directory_name,
            )
            rig.service_guard = Mock()
            rig.check_bindings = Mock()
            console = DisplayConsole(client_enabled=True)
            original_configuration = dict(console.configuration)
            query = console.query

            def startup_query(command_text, timeout_seconds=None):
                if command_text == "show version":
                    return "Product type: TY_PA5750A\nProduct Version: V1.27"
                if command_text == "show clock":
                    return (
                        "Local time: 2026-10-27 15:26:00\n"
                        "Universal time: 2026-10-27 07:26:00\n"
                    )
                return query(command_text, timeout_seconds)

            console.query = startup_query
            console.close = Mock()
            console_type.return_value.open.return_value = console

            def start_source(*args, **kwargs):
                self.assertEqual(
                    rig.original_configuration, original_configuration
                )
                self.assertEqual(console.configuration, original_configuration)
                return Mock()

            source_type.side_effect = start_source
            try:
                rig.open()
                source_type.assert_called_once()
            finally:
                self.assertEqual(rig.close(), [])

    def test_snapshot_cleanup_failure_is_fatal_and_retains_read_failure(self):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = HardwareRig({}, directory_name)
            rig.console = Mock()
            rig.status = Mock(
                side_effect=[
                    parse_sntp_status(BROADCAST_OUTPUT),
                    TimeoutError("单播查询失败"),
                    parse_sntp_status(UNICAST_OUTPUT),
                ]
            )
            rig.console.execute.side_effect = [
                RuntimeError("广播恢复失败"),
                None,
            ]
            with self.assertRaisesRegex(
                CleanupError, "广播恢复失败"
            ) as raised:
                rig.read_configuration_with_temporary_mode()
            self.assertTrue(raised.exception.ROBOT_EXIT_ON_FAILURE)
            self.assertIsInstance(raised.exception.__context__, TimeoutError)
            self.assertEqual(
                rig.console.execute.call_args_list,
                [
                    call("sntp client mode broadcast"),
                    call("no sntp client enable"),
                ],
            )

    def prepare_scenario(self, directory_name, mode):
        rig = ScenarioRig(dict(source_ip="192.168.2.10"), directory_name)
        rig.expectations = get_sntp_expectations("TY_PA5750A")
        rig.console = DisplayConsole(mode=mode)
        rig.source = Mock()
        rig.source.events_since.return_value = []
        rig.counters = Mock(return_value=dict(SntpPktClientRequestTx=0))
        rig.observe = Mock()

        def baseline(*args, **kwargs):
            rig.console.configuration["client_enabled"] = True

        rig.baseline = Mock(side_effect=baseline)
        return rig

    def test_tc01_configuration_uses_latest_mode_specific_display(self):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = self.prepare_scenario(directory_name, "unicast")
            rig.run_scenario("TC-01", "configuration")
            self.assertIn(
                "sntp client request-interval 3600", rig.console.commands
            )
            self.assertIn(
                "no sntp client request-interval", rig.console.commands
            )
            self.assertEqual(rig.status()["interval_seconds"], 1)

    @patch(
        "libraries.sntp.scenarios.synchronization.deadlines.broadcast_timeout"
    )
    def test_tc06_verifies_hidden_period_after_broadcast_observation(
        self, timeout
    ):
        for fault in (None, "ignored", "request"):
            with (
                self.subTest(fault=fault),
                tempfile.TemporaryDirectory() as directory_name,
            ):
                rig = self.prepare_scenario(directory_name, "broadcast")
                rig.observe.side_effect = lambda duration: (
                    rig.console.commands.append("广播观察结束")
                )
                if fault == "ignored":
                    rig.console.ignored_commands.add(
                        "sntp client request-interval 2"
                    )
                    with self.assertRaisesRegex(AssertionError, "未生效"):
                        rig.run_scenario("TC-06", "1")
                elif fault == "request":
                    execute = rig.console.execute

                    def emit_request(command_text):
                        output_text = execute(command_text)
                        rig.counters.return_value[
                            "SntpPktClientRequestTx"
                        ] += 1
                        return output_text

                    rig.console.execute = emit_request
                    with self.assertRaisesRegex(AssertionError, "单播请求"):
                        rig.run_scenario("TC-06", "1")
                    self.assertNotIn(
                        "sntp client mode unicast", rig.console.commands
                    )
                    continue
                else:
                    rig.run_scenario("TC-06", "1")
                    self.assertEqual(
                        rig.console.configuration["interval_seconds"], 1
                    )
                    self.assertEqual(
                        rig.console.configuration["mode"], "broadcast"
                    )
                self.assertLess(
                    rig.console.commands.index("广播观察结束"),
                    rig.console.commands.index("sntp client mode unicast"),
                )
