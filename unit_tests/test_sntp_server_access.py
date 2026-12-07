"""保护服务端来源过滤假阳性、实际源绑定及接口选择遗漏恢复的故障。"""

import json
import socket
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from libraries.errors import (
    CleanupError,
    EnvironmentSetupError,
    StopRequestedError,
)
from libraries.sntp.expectations import get_sntp_expectations
from libraries.sntp.library import SntpLibrary
from libraries.sntp.product import (
    parse_sntp_status,
    restore_commands,
    snapshot_configuration,
)
from libraries.sntp.rig import PROBE_MAX_ATTEMPTS
from libraries.sntp.scenarios import ScenarioRig
from libraries.sntp.server_access import (
    parse_ip_interfaces,
    resolve_server_access,
)
from protocols.sntp.packet import NtpPacket, pack_timestamp
from unit_tests.test_sntp_display import UNICAST_OUTPUT, DisplayConsole

IP_OUTPUT = (
    Path(__file__).parent / "fixtures/productIpInterfaces.txt"
).read_text(encoding="utf-8")


class ServerConsole(DisplayConsole):
    """模拟配置已应用后串口失败，以及字段缺失和命令未生效。"""

    def __init__(self, debug_port=False, **settings):
        super().__init__(mode="unicast", **settings)
        if debug_port is not None:
            self.configuration["server_debug_port"] = debug_port
        self.ip_output = IP_OUTPUT
        self.debug_error = None
        self.hide_debug_field = False

    def execute(self, command_text, expect_error=False):
        if not command_text.startswith("sntp server debug-port "):
            return super().execute(command_text, expect_error)
        self.commands.append(command_text)
        if command_text not in self.ignored_commands:
            self.configuration["server_debug_port"] = command_text.endswith(
                "enable"
            )
        if self.debug_error is not None:
            error, self.debug_error = self.debug_error, None
            raise error
        return ""

    def query(self, command_text, timeout_seconds=None):
        if command_text == "show ip":
            return self.ip_output
        output_text = super().query(command_text, timeout_seconds)
        if (
            "server_debug_port" in self.configuration
            and not self.hide_debug_field
        ):
            flag_text = "Y" if self.configuration["server_debug_port"] else "N"
            output_text += f"\nbSntpPortIsDebug: {flag_text}\n"
        return output_text


class ServerInterfaceTests(unittest.TestCase):
    def test_real_masks_and_both_display_formats_determine_access(self):
        """不用默认 IP 或 /24；MMS 来源允许另一 MMS 接口的网段。"""
        for target, source, name, expected in (
            ("192.0.2.65", "192.0.2.126", "eth1", True),
            ("198.51.100.129", "203.0.113.62", "macvlan1", False),
            ("203.0.113.33", "198.51.100.200", "macvlan2", False),
        ):
            with self.subTest(target=target):
                access = resolve_server_access(IP_OUTPUT, target, source)
                self.assertEqual(access["target_interface"]["interface"], name)
                self.assertEqual(access["server_debug_port"], expected)
        self.assertEqual(len(parse_ip_interfaces(IP_OUTPUT)), 4)

    def test_outside_mask_unknown_target_and_ambiguous_target_are_rejected(
        self,
    ):
        """原有本机绑定检查不证明设备允许来源；未知与重复目标不能猜测。"""
        for output, target, source in (
            (IP_OUTPUT, "192.0.2.65", "192.0.2.63"),
            (IP_OUTPUT, "198.51.100.129", "192.0.2.70"),
            (IP_OUTPUT, "192.0.2.66", "192.0.2.70"),
            (IP_OUTPUT, "127.0.0.1", "127.0.0.2"),
            (
                IP_OUTPUT + "\neth2\n  inet 192.0.2.65 netmask 255.255.255.0",
                "192.0.2.65",
                "192.0.2.70",
            ),
        ):
            with self.subTest(target=target, source=source):
                with self.assertRaises(ValueError):
                    resolve_server_access(output, target, source)

    def test_invalid_missing_duplicate_masks_fail_and_hex_masks_are_supported(
        self,
    ):
        """掩码损坏不能放宽过滤检查；覆盖 net-tools 的十六进制显示。"""
        line_text = "eth1: flags=1\n  inet 192.0.2.65 netmask "
        for mask_text in (
            "255.0.255.0",
            "0.0.0.255",
            "invalid",
            "255.255.255.0 netmask 255.255.255.192",
            "",
        ):
            with self.subTest(mask=mask_text):
                with self.assertRaises(ValueError):
                    parse_ip_interfaces(line_text + mask_text)
        parsed = parse_ip_interfaces(line_text + "0xffffffc0")
        self.assertEqual(parsed[0]["network"], "192.0.2.64/26")


class ServerAccessTests(unittest.TestCase):
    def make_rig(self, debug_port=False, **settings):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        rig = ScenarioRig(
            dict(
                device_ip="192.0.2.65",
                source_ip="192.0.2.70",
                **settings,
            ),
            temporary_directory.name,
        )
        rig.console = ServerConsole(debug_port)
        rig.original_configuration = (
            rig.read_configuration_with_temporary_mode()
        )
        rig.expectations = get_sntp_expectations("TY_PA5745A")
        rig.source = Mock()
        return rig

    def events(self, rig, kind):
        path = rig.recorder.output_root / "sntp.jsonl"
        return [
            event
            for line in path.read_text(encoding="utf-8").splitlines()
            if (event := json.loads(line))["kind"] == kind
        ]

    def probe_socket(self, rig):
        """根据本轮实际请求构造应答，避免旧响应也能通过合法基线。"""
        socket_handle = Mock()
        socket_handle.getsockname.return_value = (
            rig.settings["source_ip"],
            49152,
        )

        def receive(size):
            request, peer = socket_handle.sendto.call_args.args
            if not rig.console.configuration["server_enabled"]:
                raise socket.timeout()
            if (
                len(request) < 48
                or request[0] & 7 not in (1, 3)
                or not 1 <= (request[0] >> 3) & 7 <= 4
                or rig.console.configuration["server_tssm"]
                and request[12:16] != b"TSSM"
            ):
                raise socket.timeout()
            synchronized = rig.console.configuration["client_enabled"]
            return (
                NtpPacket(
                    mode=2 if request[0] & 7 == 1 else 4,
                    li=0 if synchronized else 3,
                    stratum=1 if synchronized else 0,
                    poll=6,
                    originate=request[40:48],
                    receive=pack_timestamp(time.time()),
                    transmit=pack_timestamp(time.time()),
                ).encode(),
                peer,
            )

        socket_handle.recvfrom.side_effect = receive
        socket_patch = patch("libraries.sntp.rig.socket.socket")
        socket_type = socket_patch.start()
        self.addCleanup(socket_patch.stop)
        socket_type.return_value.__enter__.return_value = socket_handle
        rig.clock = Mock(
            side_effect=lambda: dict(
                utc_seconds=int(time.time()), monotonic=time.monotonic()
            )
        )
        return socket_handle

    def test_optional_status_is_strict_and_restore_precedes_server_enable(
        self,
    ):
        """选择独立于启停，原来为 Y/N 均须恢复，其他机型不能收到新增命令。"""
        self.assertNotIn(
            "server_debug_port", parse_sntp_status(UNICAST_OUTPUT)
        )
        for flag_text, expected in (("Y", True), ("N", False)):
            snapshot = snapshot_configuration(
                parse_sntp_status(
                    UNICAST_OUTPUT + f"\nbSntpPortIsDebug: {flag_text}"
                )
            )
            self.assertEqual(snapshot["server_debug_port"], expected)
            snapshot["server_enabled"] = True
            commands = restore_commands(snapshot)
            debug_command = "sntp server debug-port " + (
                "enable" if expected else "disable"
            )
            self.assertLess(
                commands.index(debug_command),
                commands.index("sntp server enable"),
            )
        for field in (
            "bSntpPortIsDebug: X",
            "bSntpPortIsDebug:",
            "bSntpPortIsDebug: Y\nbSntpPortIsDebug: N",
        ):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    parse_sntp_status(UNICAST_OUTPUT + "\n" + field)

    def test_switch_readback_restore_and_no_redundant_switch(self):
        """实际改变并恢复原值，回读未生效须失败；同值不能重复修改。"""
        rig = self.make_rig()
        rig.prepare_server_access()
        self.assertTrue(rig.console.configuration["server_debug_port"])
        self.assertFalse(rig.console.configuration["server_enabled"])
        self.assertEqual(rig.restore(), [])
        self.assertFalse(rig.console.configuration["server_debug_port"])
        self.assertIsNone(rig.server_access)
        self.assertFalse(
            self.events(rig, "cleanup")[-1]["restored_configuration"][
                "server_debug_port"
            ]
        )
        rig = self.make_rig(True)
        rig.prepare_server_access()
        self.assertEqual(rig.console.commands, [])
        rig = self.make_rig()
        rig.console.ignored_commands.add("sntp server debug-port enable")
        with self.assertRaisesRegex(EnvironmentSetupError, "回读不符"):
            rig.prepare_server_access()
        self.assertTrue(rig.configuration_touched)

    def test_mms_selection_and_broadcast_snapshot_restore_original_debug_value(
        self,
    ):
        """广播隐藏周期查询不能丢失 Y，MMS 测试后仍须恢复该原值。"""
        rig = self.make_rig(True)
        rig.console.configuration.update(mode="broadcast", client_enabled=True)
        rig.original_configuration = (
            rig.read_configuration_with_temporary_mode()
        )
        original = dict(rig.original_configuration)
        self.assertEqual(rig.console.configuration, original)
        rig.settings.update(
            device_ip="198.51.100.129", source_ip="203.0.113.62"
        )
        rig.prepare_server_access()
        self.assertFalse(rig.console.configuration["server_debug_port"])
        self.assertEqual(rig.restore(), [])
        self.assertEqual(rig.console.configuration, original)

    def test_first_broadcast_snapshot_detects_field_lost_during_hidden_query(
        self,
    ):
        """启动快照尚未建立时，也不能忽略已经见过的接口选择字段。"""
        rig = self.make_rig(True)
        rig.original_configuration = None
        rig.server_debug_port_supported = False
        rig.console.configuration["mode"] = "broadcast"
        query = rig.console.query

        def hide_unicast_field(command_text, timeout_seconds=None):
            rig.console.hide_debug_field = (
                rig.console.configuration["mode"] == "unicast"
            )
            return query(command_text, timeout_seconds)

        rig.console.query = hide_unicast_field
        with self.assertRaisesRegex(AssertionError, "字段缺失"):
            rig.read_configuration_with_temporary_mode()
        self.assertEqual(rig.console.configuration["mode"], "broadcast")

    def test_unsupported_missing_and_lost_fields_have_distinct_outcomes(self):
        """其他机型无需接口命令，5745 缺失或已有字段消失不能降级通过。"""
        rig = self.make_rig(None)
        rig.expectations = get_sntp_expectations("TY_PA5750A")
        rig.console.query = Mock(wraps=rig.console.query)
        rig.prepare_server_access()
        rig.console.query.assert_called_once_with("show sntp", None)
        self.assertEqual(rig.console.commands, [])
        self.assertFalse(rig.server_access["supported"])
        rig.expectations = get_sntp_expectations("TY_PA5745B")
        with self.assertRaisesRegex(EnvironmentSetupError, "应显示"):
            rig.prepare_server_access()
        rig = self.make_rig()
        rig.console.hide_debug_field = True
        with self.assertRaisesRegex(EnvironmentSetupError, "字段缺失"):
            rig.prepare_server_access()
        rig.configuration_touched = True
        self.assertTrue(rig.restore())

    def test_wrong_source_fails_before_configuration_or_probe(self):
        """网段错误必须作为环境失败，不能继续发送用来判定拒绝的报文。"""
        rig = self.make_rig()
        rig.settings["source_ip"] = "192.0.2.63"
        with patch("libraries.sntp.rig.socket.socket") as socket_type:
            with self.assertRaisesRegex(EnvironmentSetupError, "不属于"):
                rig.prepare_server_access()
            self.assertEqual(rig.console.commands, [])
            with self.assertRaises(EnvironmentSetupError):
                rig.probe(expected_reply=False)
            socket_type.assert_not_called()

    def test_binding_and_legal_baseline_are_required_before_negative_probe(
        self,
    ):
        """绑定、合法请求字段和本轮应答关联共同保护拒绝测试假阳性。"""
        rig = self.make_rig()
        rig.prepare_server_access()
        probe_socket = self.probe_socket(rig)
        with self.assertRaisesRegex(EnvironmentSetupError, "合法应答基线"):
            rig.probe(expected_reply=False)
        probe_socket.sendto.assert_not_called()
        rig.configure(["sntp server enable"])
        rig.verify_server_ready()
        probe_socket.bind.assert_called_with(("192.0.2.70", 0))
        request = self.events(rig, "probeRequest")[-1]
        raw = bytes.fromhex(request["raw_hex"])
        self.assertEqual(raw[0], 0x23)
        self.assertEqual(raw[12:16], b"TSSM")
        self.assertEqual(request["source"], ["192.0.2.70", 49152])
        self.assertTrue(self.events(rig, "serverReadiness")[-1]["passed"])
        probe_socket.getsockname.return_value = ("192.0.2.71", 49152)
        sent_count = probe_socket.sendto.call_count
        with self.assertRaisesRegex(EnvironmentSetupError, "实际绑定"):
            rig.probe()
        self.assertEqual(probe_socket.sendto.call_count, sent_count)
        probe_socket.bind.side_effect = OSError("本机地址已移除")
        with self.assertRaisesRegex(EnvironmentSetupError, "绑定或发送"):
            rig.probe()

    def test_failed_legal_probe_never_reaches_abnormal_packet(self):
        """源过滤或服务故障导致合法请求无响应时，异常报文不得被判通过。"""
        rig = self.make_rig()
        probe_socket = self.probe_socket(rig)
        probe_socket.recvfrom.side_effect = socket.timeout()
        with patch("libraries.sntp.rig.time.sleep"):
            with self.assertRaisesRegex(AssertionError, "未在"):
                rig.run_scenario("TC-13", "server:mode:0")
        # 探针现在会在截止时间内重发，未应答时用满全部尝试次数。
        self.assertEqual(probe_socket.sendto.call_count, PROBE_MAX_ATTEMPTS)
        self.assertFalse(rig.server_access["verified"])
        self.assertFalse(self.events(rig, "serverReadiness")[-1]["passed"])

    def test_old_reply_fails_baseline_and_blocks_negative_probe(self):
        """收到 UDP 也不够，Originate 不属于本轮请求必须失败。"""
        rig = self.make_rig()
        rig.prepare_server_access()
        rig.configure(["sntp server enable"])
        probe_socket = self.probe_socket(rig)
        receive = probe_socket.recvfrom.side_effect

        def old_reply(size):
            raw, peer = receive(size)
            return raw[:24] + bytes(8) + raw[32:], peer

        probe_socket.recvfrom.side_effect = old_reply
        with self.assertRaisesRegex(AssertionError, "Originate"):
            rig.verify_server_ready()
        with self.assertRaisesRegex(EnvironmentSetupError, "合法应答基线"):
            rig.probe(expected_reply=False)
        # 收到应答即停止重发，因此只发送一次。
        self.assertEqual(probe_socket.sendto.call_count, 1)

    def test_switches_and_rejected_packet_require_positive_control(self):
        """检查真实场景调用次序，保护全关假阳性和异常报文后的服务中断。"""
        for case_id, variant in (
            ("TC-12", "unicast:off"),
            ("TC-13", "server:mode:0"),
        ):
            with self.subTest(case=case_id):
                rig = self.make_rig()
                self.probe_socket(rig)
                rig.baseline = Mock(
                    side_effect=lambda mode: rig.console.configuration.update(
                        client_enabled=True,
                        server_enabled=False,
                        server_tssm=True,
                    )
                )
                rig.counters = Mock(
                    return_value=dict(SntpPktClientRequestTx=0)
                )
                rig.source.events_since.return_value = []
                rig.observe = Mock()
                rig.check_real_time_unchanged = Mock()
                with patch("libraries.sntp.rig.time.sleep"):
                    rig.run_scenario(case_id, variant)
                self.assertEqual(
                    [
                        event["expected_reply"]
                        for event in self.events(rig, "probeRequest")
                    ],
                    [True, False, False]
                    if case_id == "TC-12"
                    else [True, False, True],
                )

    def test_switches_keep_full_reply_checks_for_both_request_modes(self):
        """合并后两种请求的坏应答仍须失败，原拒绝测试未覆盖此正常分支。"""
        faults = (None, "version", "mode", "originate", "transmit", "li")
        for mode in ("unicast", "broadcast"):
            for combination in ("server", "both"):
                for failed_mode in (1, 3):
                    for fault in faults:
                        with self.subTest(
                            mode=mode,
                            combination=combination,
                            failed_mode=failed_mode,
                            fault=fault,
                        ):
                            rig = self.make_rig()
                            probe_socket = self.probe_socket(rig)
                            receive = probe_socket.recvfrom.side_effect
                            rig.baseline = Mock(
                                side_effect=lambda mode: (
                                    rig.console.configuration.update(
                                        client_enabled=True,
                                        server_enabled=False,
                                        server_tssm=True,
                                    )
                                )
                            )
                            rig.counters = Mock(
                                return_value=dict(SntpPktClientRequestTx=0)
                            )
                            rig.source.events_since.return_value = []
                            rig.observe = Mock()
                            rig.samples = Mock()
                            rig.assert_clock_near_source = Mock()
                            rig.check_real_time_unchanged = Mock()

                            def receive_reply(size):
                                raw_reply, peer = receive(size)
                                request = probe_socket.sendto.call_args.args[0]
                                if (
                                    not fault
                                    or probe_socket.sendto.call_count == 1
                                    or request[0] & 7 != failed_mode
                                ):
                                    return raw_reply, peer
                                reply = NtpPacket.decode(raw_reply)
                                wrong_value = {
                                    "version": 7,
                                    "mode": 7,
                                    "originate": bytes(8),
                                    "transmit": bytes(8),
                                    "li": (reply.li + 1) % 4,
                                }[fault]
                                return (
                                    replace(
                                        reply, **{fault: wrong_value}
                                    ).encode(),
                                    peer,
                                )

                            probe_socket.recvfrom.side_effect = receive_reply
                            if fault:
                                with self.assertRaises(AssertionError):
                                    rig.run_scenario(
                                        "TC-12", f"{mode}:{combination}"
                                    )
                            else:
                                rig.run_scenario(
                                    "TC-12", f"{mode}:{combination}"
                                )
                            evidence = self.events(rig, "switchProbe")
                            self.assertEqual(
                                [event["request_mode"] for event in evidence],
                                [1, 3],
                            )
                            self.assertEqual(
                                [event["passed"] for event in evidence],
                                [
                                    not fault or request_mode != failed_mode
                                    for request_mode in (1, 3)
                                ],
                            )

    def test_switch_probes_propagate_stop_environment_and_cleanup_errors(self):
        """请求合并不能吞掉停止类异常，原清理测试未覆盖应答检查循环。"""
        for error in (
            StopRequestedError("停止请求"),
            EnvironmentSetupError("环境失效"),
            CleanupError("清理失败"),
        ):
            with self.subTest(error=type(error).__name__):
                rig = self.make_rig()
                rig.baseline = Mock()
                rig.prepare_server_access = Mock()
                rig.verify_server_ready = Mock()
                rig.configure = Mock()
                rig.samples = Mock()
                rig.wait_state = Mock()
                rig.assert_clock_near_source = Mock()
                rig.probe = Mock(side_effect=error)
                with self.assertRaises(type(error)) as raised:
                    rig.run_scenario("TC-12", "unicast:both")
                self.assertIs(raised.exception, error)
                self.assertEqual(rig.probe.call_count, 1)
                evidence = self.events(rig, "switchProbe")
                self.assertEqual(len(evidence), 1)
                self.assertFalse(evidence[0]["passed"])

    def test_server_lifecycle_selects_once_and_checks_every_enabled_cycle(
        self,
    ):
        """循环中不重复切换接口，每轮及最后启用均需真实合法应答。"""
        rig = self.make_rig()
        rig.console.configuration["server_tssm"] = False
        self.probe_socket(rig)
        rig.run_scenario("TC-15", "server")
        self.assertEqual(
            rig.console.commands.count("sntp server debug-port enable"), 1
        )
        self.assertEqual(len(self.events(rig, "serverReadiness")), 31)
        self.assertEqual(len(self.events(rig, "probeReply")), 31)
        self.assertTrue(rig.console.configuration["server_tssm"])

    def test_probe_records_source_from_real_local_udp_socket(self):
        """使用回环临时端口验证实际源绑定，不占用设备或主机 UDP 123。"""
        rig = self.make_rig(None)
        rig.settings.update(device_ip="127.0.0.1", source_ip="127.0.0.1")
        rig.expectations = get_sntp_expectations("TY_PA5750A")
        rig.prepare_server_access()
        rig.configure(["sntp server enable"])
        rig.clock = Mock(
            side_effect=lambda: dict(
                utc_seconds=int(time.time()), monotonic=time.monotonic()
            )
        )
        with (
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client,
        ):
            listener.bind(("127.0.0.1", 0))
            listener.settimeout(1)
            proxy = Mock(wraps=client)

            def send_local(raw_request, peer):
                sent_size = client.sendto(raw_request, listener.getsockname())
                received, actual_source = listener.recvfrom(65535)
                self.assertEqual(received, raw_request)
                self.assertEqual(actual_source, client.getsockname())
                reply = NtpPacket(
                    li=3,
                    stratum=0,
                    poll=6,
                    originate=received[40:48],
                    receive=pack_timestamp(time.time()),
                    transmit=pack_timestamp(time.time()),
                )
                listener.sendto(reply.encode(), actual_source)
                return sent_size

            def receive_local(size):
                raw_reply, peer = client.recvfrom(size)
                self.assertEqual(peer, listener.getsockname())
                return raw_reply, ("127.0.0.1", 123)

            proxy.sendto.side_effect = send_local
            proxy.recvfrom.side_effect = receive_local
            with patch("libraries.sntp.rig.socket.socket") as socket_type:
                socket_type.return_value.__enter__.return_value = proxy
                rig.verify_server_ready()
            self.assertEqual(
                self.events(rig, "probeRequest")[-1]["source"],
                list(client.getsockname()),
            )

    def test_partial_command_failure_and_stop_both_restore_applied_selection(
        self,
    ):
        """设备执行后串口才报错也必须恢复；已有恢复测试未覆盖接口选择。"""
        for error in (TimeoutError("串口超时"), StopRequestedError("停止")):
            with self.subTest(error=type(error).__name__):
                rig = self.make_rig()
                rig.console.debug_error = error
                with self.assertRaises(
                    (EnvironmentSetupError, StopRequestedError)
                ):
                    rig.prepare_server_access()
                self.assertTrue(rig.configuration_touched)
                self.assertTrue(rig.console.configuration["server_debug_port"])
                self.assertEqual(rig.restore(), [])
                self.assertFalse(
                    rig.console.configuration["server_debug_port"]
                )

    def test_restore_mismatch_is_cleanup_failure_and_requests_robot_stop(self):
        """丢弃恢复命令不能留下通过结论，复用已有 Robot 停止后续组的机制。"""
        rig = self.make_rig()
        rig.run_scenario = Mock(
            side_effect=lambda *args: rig.prepare_server_access()
        )
        rig.console.ignored_commands.add("sntp server debug-port disable")
        keyword_library = SntpLibrary()
        keyword_library.rig = rig
        with self.assertRaises(CleanupError) as raised:
            keyword_library.run_scenario("TC-13", "server:valid:3,4")
        self.assertTrue(raised.exception.ROBOT_EXIT_ON_FAILURE)
        self.assertEqual(
            keyword_library.results[-1]["outcome"], "cleanupFailure"
        )
        self.assertTrue(rig.configuration_touched)
