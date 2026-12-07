"""硬件执行上下文、带截止时间的等待、证据与参数恢复。"""

import contextlib
import logging
import socket
import time

from libraries.device.console import SwitchConsole
from libraries.device.settings import require_credentials
from libraries.errors import (
    CleanupError,
    CommunicationError,
    DeviceOutputError,
    EnvironmentSetupError,
    StopRequestedError,
    TesterError,
    WaitTimeoutError,
)
from libraries.run_evidence import update_run_metadata
from libraries.sntp.checks import (
    check_reply_header,
    check_reply_timestamps,
    require,
)
from libraries.sntp.clock_observer import ClockObserver
from libraries.sntp.descriptions import describe_status
from libraries.sntp.environment import TimeServiceGuard
from libraries.sntp.evidence import EvidenceRecorder
from libraries.sntp.expectations import get_sntp_expectations
from libraries.sntp.models import ConfigurationSnapshot, SntpStatus
from libraries.sntp.product import (
    client_initialization_commands,
    configuration_fields,
    parse_counters,
    parse_device_version,
    parse_sntp_status,
    snapshot_configuration,
)
from libraries.sntp.recovery_manager import RecoveryManager
from libraries.sntp.server_access import resolve_server_access
from libraries.sntp.settings import METADATA_FIELDS, validate_settings
from protocols.sntp.packet import (
    NtpPacket,
    pack_timestamp,
)
from protocols.sntp.server import SntpSource

logger = logging.getLogger(__name__)

PROBE_RETRY_INTERVAL_SECONDS = 0.4
PROBE_MAX_ATTEMPTS = 4


class HardwareRig:
    def __init__(self, settings, output_directory):
        self.settings = settings
        self.recorder = EvidenceRecorder(output_directory)
        self.console = None
        self.source = None
        self.auxiliary_sources = []
        self.original_configuration: ConfigurationSnapshot | None = None
        self.device_info = {}
        self.expectations = get_sntp_expectations(None)
        self.clock_touched = False
        self.configuration_touched = False
        self.server_access = None
        self.server_debug_port_supported = False
        self.service_guard = TimeServiceGuard(recorder=self.recorder)
        self.restoring = False
        self.case_id = "SNTP"
        self.stage_logger = None
        self.clock_observer = ClockObserver(self)
        self.recovery_manager = RecoveryManager(self)

    def log_stage(self, stage, description):
        message = f"[{self.case_id}][{stage}] {description}"
        if self.stage_logger is not None:
            self.stage_logger(message)
        else:
            logger.info(message)

    def check_cancelled(self):
        if (
            not self.restoring
            and (self.recorder.output_root / "cancel.request").exists()
        ):
            raise StopRequestedError(
                "收到本地停止请求，已进入收尾；其余场景不再执行。"
            )

    def check_source(self):
        for source in (self.source, *self.auxiliary_sources):
            if source is None:
                continue
            label = "主时间源" if source is self.source else "附加时间源"
            try:
                source.raise_if_failed()
            except RuntimeError as error:
                endpoint = f"{source.bind_ip}:{source.port}"
                if isinstance(error.__cause__, OSError):
                    raise EnvironmentSetupError(
                        f"{label} {endpoint} 失效：{error}"
                    ) from error
                raise TesterError(
                    f"{label} {endpoint} 内部异常：{error}"
                ) from error

    def open(self):
        self.check_cancelled()
        self.settings = settings = validate_settings(self.settings)
        update_run_metadata(
            self.recorder.output_root,
            settings=settings,
            setting_fields=METADATA_FIELDS,
            specialty="sntp",
        )
        require_credentials()
        try:
            # 先检查两源的本机归属，再按既有授权处理服务；失败时不触碰设备。
            self.check_bindings(
                [
                    (settings["source_ip"], 0),
                    (settings["secondary_source_ip"], 0),
                ]
            )
            self.check_cancelled()
            self.service_guard.prepare()
            self.check_bindings(
                [
                    (settings["source_ip"], 123),
                    (settings["secondary_source_ip"], 123),
                    (settings["source_ip"], 124),
                ]
            )
            self.check_cancelled()
            self.console = SwitchConsole(
                settings["serial_port"],
                timeout_seconds=settings["command_timeout_seconds"],
                recorder=self.recorder,
            ).open()
            self.console.execution_view()
            version_text = self.console.query("show version")
            (self.recorder.output_root / "deviceVersion.txt").write_text(
                version_text, encoding="utf-8"
            )
            self.device_info = parse_device_version(version_text)
            self.expectations = get_sntp_expectations(
                self.device_info["model"], settings["originate_compatible"]
            )
            update_run_metadata(
                self.recorder.output_root,
                device=self.device_info,
                extensions={"expectations": self.expectations},
                specialty="sntp",
            )
            self.original_configuration = (
                self.read_configuration_with_temporary_mode()
            )
            clock_data = self.clock()
            self.recorder(
                dict(
                    kind="original_configuration",
                    configuration=self.original_configuration,
                    clock=clock_data,
                )
            )
            self.source = SntpSource(
                settings["source_ip"],
                123,
                settings["device_ip"],
                settings["broadcast_address"],
                self.recorder,
            ).start()
        except BaseException as error:
            cleanup_errors = self.close()
            if cleanup_errors:
                raise CleanupError(
                    f"硬件准备失败：{error}；清理错误：{cleanup_errors}"
                ) from error
            if isinstance(error, DeviceOutputError):
                raise EnvironmentSetupError(
                    f"设备初始输出无法建立配置快照：{error}"
                ) from error
            if isinstance(
                error,
                (
                    AssertionError,
                    EnvironmentSetupError,
                    TesterError,
                ),
            ):
                raise
            if isinstance(error, OSError):
                raise EnvironmentSetupError(
                    f"硬件准备失败：{error}；清理错误：{cleanup_errors}"
                ) from error
            raise TesterError(
                f"硬件准备发生测试器内部错误：{type(error).__name__}：{error}"
            ) from error
        return self

    def check_bindings(self, endpoints):
        with contextlib.ExitStack() as socket_stack:
            for bind_ip, port in endpoints:
                socket_handle = socket_stack.enter_context(
                    socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                )
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    socket_handle.setsockopt(
                        socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1
                    )
                try:
                    socket_handle.bind((bind_ip, port))
                except OSError as error:
                    endpoint_text = f"{bind_ip}:{port}" if port else bind_ip
                    raise EnvironmentSetupError(
                        f"本地测试源 {endpoint_text} 无法绑定，"
                        f"请检查地址是否已配置及端口占用：{error}"
                    ) from error

    def status(self, timeout_seconds=None) -> SntpStatus:
        output = self.console.query("show sntp", timeout_seconds)
        try:
            status_data = parse_sntp_status(output)
        except ValueError as error:
            raise DeviceOutputError(str(error)) from error
        if "server_debug_port" in status_data:
            self.server_debug_port_supported = True
        elif self.server_debug_port_supported or (
            self.original_configuration is not None
            and "server_debug_port" in self.original_configuration
        ):
            raise DeviceOutputError("已支持的 bSntpPortIsDebug 字段缺失。")
        return status_data

    def read_configuration_with_temporary_mode(self):
        """广播隐藏单播周期；仅在计时观察之外临时切换查询并恢复。"""
        status_data = self.status()
        if status_data["mode"] == "unicast":
            return snapshot_configuration(status_data)
        visible_configuration = {
            field_name: status_data[field_name]
            for field_name in configuration_fields(status_data)
            if field_name != "interval_seconds"
        }
        try:
            self.console.configure(
                ["no sntp client enable", "sntp client mode unicast"]
            )
            unicast_status = self.status()
            require(
                unicast_status["mode"] == "unicast"
                and not unicast_status["client_enabled"],
                "查询广播模式下未显示的单播周期时，未进入关闭校时的单播模式。",
            )
            status_data["interval_seconds"] = unicast_status[
                "interval_seconds"
            ]
        finally:
            cleanup_errors = []
            for command_text in (
                "sntp client mode broadcast",
                "sntp client enable"
                if visible_configuration["client_enabled"]
                else "no sntp client enable",
            ):
                try:
                    self.console.configuration_view()
                    self.console.execute(command_text)
                except BaseException as error:
                    cleanup_errors.append(str(error))
            try:
                restored_status = self.status()
                restored_configuration = {
                    field_name: restored_status[field_name]
                    for field_name in visible_configuration
                }
                require(
                    restored_configuration == visible_configuration,
                    "查询单播周期后恢复原模式和开关，设备查询结果不符。",
                )
            except BaseException as error:
                cleanup_errors.append(str(error))
            self.recorder(
                dict(kind="configurationQueryCleanup", errors=cleanup_errors)
            )
            if cleanup_errors:
                raise CleanupError(
                    f"读取隐藏单播周期后恢复失败：{cleanup_errors}"
                )
        return snapshot_configuration(status_data)

    def clock(self):
        return self.clock_observer.clock()

    def counters(self):
        output = self.console.query("show protocol")
        try:
            return parse_counters(output)
        except ValueError as error:
            raise DeviceOutputError(str(error)) from error

    def broadcast_receive_baseline(self, observations):
        self.log_stage(
            "隔离正常流量", "停止正常广播，等待客户端接收计数连续0.5秒稳定。"
        )
        self.source.configure(reply_enabled=False, broadcast_enabled=False)
        last_rx = None
        stable_since = None

        def settled(remaining_seconds):
            nonlocal last_rx, stable_since
            observed_at = time.monotonic()
            response_rx = self.counters()["SntpPktClientResponseRx"]
            observations.append(
                dict(monotonic=observed_at, response_rx=response_rx)
            )
            if response_rx != last_rx:
                last_rx = response_rx
                stable_since = time.monotonic()
            if observed_at - stable_since >= 0.5:
                return observations[-1]
            return None

        sample = self.wait(
            settled, 2, "正常广播停止后客户端接收计数连续0.5秒稳定", 0.1
        )
        return sample["response_rx"]

    def configure(self, command_texts, expected=None):
        self.log_stage(
            "配置", f"执行 {len(command_texts)} 条设备运行配置命令。"
        )
        self.configuration_touched = True
        if "sntp client enable" in command_texts:
            self.clock_touched = True
        self.console.configure(command_texts)
        if expected is not None:
            status_data = self.status()
            for field_name, expected_value in expected.items():
                require(
                    status_data.get(field_name) == expected_value,
                    "配置回读不符；预期："
                    + describe_status({field_name: expected_value})
                    + "；实际："
                    + describe_status(
                        {field_name: status_data.get(field_name)}
                    ),
                )

    def _evaluate_predicate(self, predicate, remaining_seconds, description):
        """单次串口抖动不应中止整段等待，超时仍由外层统一判定。"""
        try:
            return predicate(remaining_seconds)
        except (CommunicationError, TimeoutError) as error:
            self.log_stage("等待重试", description + "：" + str(error))
            return None

    def wait(
        self, predicate, timeout_seconds, description, interval_seconds=0.2
    ):
        deadline = time.monotonic() + timeout_seconds
        while True:
            self.check_cancelled()
            self.check_source()
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                raise WaitTimeoutError(
                    f"等待超时（上限 {timeout_seconds:g} 秒）：{description}"
                )
            result = self._evaluate_predicate(
                predicate, remaining_seconds, description
            )
            if result:
                return result
            time.sleep(
                min(interval_seconds, max(0, deadline - time.monotonic()))
            )

    def wait_state(self, expected, timeout_seconds=8):
        last_status = None
        description = describe_status(expected)
        self.log_stage("状态检查", "等待设备查询结果满足：" + description)

        def check(remaining_seconds):
            nonlocal last_status
            status_data = self.status(
                min(
                    remaining_seconds,
                    self.settings.get("command_timeout_seconds", 5),
                )
            )
            last_status = {
                field_name: status_data.get(field_name)
                for field_name in expected
            }
            return (
                status_data
                if all(
                    status_data.get(key_name) == value
                    for key_name, value in expected.items()
                )
                else None
            )

        try:
            status_data = self.wait(
                check,
                timeout_seconds,
                "设备状态：" + description,
                self.settings.get("poll_interval_seconds", 0.5),
            )
        except WaitTimeoutError as error:
            observed = (
                describe_status(last_status)
                if last_status is not None
                else "尚未取得设备状态"
            )
            raise WaitTimeoutError(
                f"{error}；最后观察：{observed}；"
                f"证据：{self.recorder.output_root / 'serial.jsonl'}、"
                f"{self.recorder.output_root / 'sntp.jsonl'}"
            ) from error
        self.log_stage("状态检查", "设备查询结果已满足：" + description)
        return status_data

    def wait_new_unicast_request(self, timeout_seconds=5):
        """同步后等待新请求，避免使用首次校时前的旧 T3 核对恢复。"""
        cursor = self.source.cursor()
        self.wait(
            lambda remaining: self.source.events_since(cursor, "request"),
            timeout_seconds,
            "恢复同步后的新单播请求",
        )

    def observe(self, duration_seconds, callback=None, interval_seconds=0.2):
        deadline = time.monotonic() + duration_seconds
        values = []
        while time.monotonic() < deadline:
            self.check_cancelled()
            self.check_source()
            if callback:
                values.append(callback())
            time.sleep(
                min(interval_seconds, max(0, deadline - time.monotonic()))
            )
        return values

    def baseline(self, mode="unicast", offset_seconds=0):
        self.log_stage(
            "正常通信检查",
            f"建立{'单播' if mode == 'unicast' else '广播'}同步；"
            "先确认正常报文、状态和实际时钟；"
            f"时间源相对主机UTC偏移 {offset_seconds:g} 秒。",
        )
        if offset_seconds:
            self.clock_touched = True
        self.source.clock.set_offset(offset_seconds)
        self.source.configure(
            broadcast_enabled=mode == "broadcast",
            reply_enabled=mode == "unicast",
        )
        cursor = self.source.cursor()
        before_counters = self.counters()
        self.configure(
            client_initialization_commands(mode, self.settings["source_ip"]),
            dict(
                client_enabled=True,
                server_enabled=False,
                mode=mode,
                interval_seconds=1 if mode == "unicast" else None,
                server_ip=self.settings["source_ip"],
                client_tssm=True,
                server_tssm=True,
                stratum_check=True,
            ),
        )
        try:
            status_data = self.wait_state(
                dict(
                    state="sync",
                    time_source="sntp",
                    alarms=("N", "N", "N"),
                    operation_status="local system clock synchronized",
                ),
                self.settings.get("sync_timeout_seconds", 8),
            )
        except (WaitTimeoutError, TimeoutError) as error:
            after_counters = self.counters()
            requests = self.source.events_since(cursor, "request")
            replies = self.source.events_since(cursor, "reply")
            delta = {
                key_name: after_counters[key_name] - before_counters[key_name]
                for key_name in before_counters
            }
            detail = (
                f"源 {self.settings['source_ip']}:123，"
                f"设备 {self.settings['device_ip']}，请求 {len(requests)}，"
                f"应答 {len(replies)}，计数增量 {delta}"
            )
            if mode == "unicast" and (
                not requests
                and delta["SntpPktClientRequestTx"] > 0
                or replies
                and delta["SntpPktClientResponseRx"] == 0
            ):
                raise CommunicationError(
                    "单播通信基线未建立，请检查链路、返回路径或防火墙；"
                    + detail
                ) from error
            raise AssertionError(
                f"设备未完成同步基线；{detail}；{error}"
            ) from error
        sample_cursor = self.source.cursor()
        initial_rx = self.counters()["SntpPktClientResponseRx"]
        event_kind = "reply" if mode == "unicast" else "broadcast"
        self.wait(
            lambda remaining: (
                len(self.source.events_since(sample_cursor, event_kind)) >= 2
            ),
            5,
            "同步后至少两个新发送样本",
        )
        status_data = self.wait_state(
            dict(state="sync", time_source="sntp", alarms=("N", "N", "N")), 3
        )
        self.recorder(
            dict(
                kind="baselineReception",
                receive_delta=(
                    self.counters()["SntpPktClientResponseRx"] - initial_rx
                ),
            )
        )
        self.assert_clock_near_source()
        if mode == "broadcast":
            require(
                status_data["receive_timeout_seconds"]
                == self.expectations["broadcast_timeout_multiplier"]
                and status_data["delta_ms"] is None,
                "广播基线的接收超时或往返时延显示不符。",
            )
        return status_data

    def assert_clock_near_source(self, tolerance_seconds=2):
        return self.clock_observer.assert_clock_near_source(tolerance_seconds)

    def reference_phase(self):
        return self.clock_observer.reference_phase()

    def measure_clock_phase(self, timeout_seconds=5):
        return self.clock_observer.measure_clock_phase(timeout_seconds)

    def auxiliary_source(self, bind_ip=None, port=124, clock=None):
        try:
            source = SntpSource(
                bind_ip or self.settings["source_ip"],
                port,
                self.settings["device_ip"],
                self.settings.get("broadcast_address"),
                self.recorder,
                clock or self.source.clock,
            ).start()
        except OSError as error:
            raise EnvironmentSetupError(
                f"附加测试源绑定失败，请核对预先配置的地址和端口：{error}"
            ) from error
        self.auxiliary_sources.append(source)
        return source

    def prepare_server_access(self):
        """只准备接口选择，不改变服务端开关或客户端校时状态。"""
        self.check_cancelled()
        self.server_access = None
        evidence = dict(
            kind="serverAccessPreparation",
            device_ip=self.settings["device_ip"],
            source_ip=self.settings["source_ip"],
            prepared=False,
        )
        self.log_stage(
            "服务端准备",
            "识别交换机应答接口，检查测试电脑的发送地址是否属于允许网段。",
        )
        try:
            status_data = self.status()
            supported = "server_debug_port" in status_data
            evidence["supported"] = supported
            if not supported:
                if self.expectations.get("server_debug_port_required"):
                    raise ValueError(
                        "该设备应显示 bSntpPortIsDebug，不能跳过接口选择检查。"
                    )
            else:
                if (
                    self.original_configuration is None
                    or "server_debug_port" not in self.original_configuration
                ):
                    raise ValueError(
                        "启动快照未保存服务端接口选择，禁止修改。"
                    )
                evidence["before"] = status_data["server_debug_port"]
                access = resolve_server_access(
                    self.console.query("show ip"),
                    self.settings["device_ip"],
                    self.settings["source_ip"],
                )
                evidence.update(access)
                target_state = access["server_debug_port"]
                if status_data["server_debug_port"] != target_state:
                    self.configure(
                        [
                            "sntp server debug-port "
                            + ("enable" if target_state else "disable")
                        ]
                    )
                evidence["after"] = self.status()["server_debug_port"]
                require(
                    evidence["after"] == target_state,
                    "服务端接口选择回读不符。",
                )
            evidence["prepared"] = True
            self.server_access = dict(evidence, verified=False)
        except (StopRequestedError, CleanupError):
            raise
        except (AssertionError, ValueError, OSError, RuntimeError) as error:
            evidence["reason"] = str(error)
            raise EnvironmentSetupError(
                f"服务端访问环境准备失败：{error}"
            ) from error
        finally:
            self.recorder(evidence)

    def verify_server_ready(self):
        """在本场景状态下验证新合法请求，不隐式修改任何开关。"""
        self.log_stage(
            "应答通信检查",
            "发送携带产品标识TSSM、版本4、模式3的合法时间请求。",
        )
        evidence = dict(kind="serverReadiness", passed=False)
        if self.server_access is not None:
            self.server_access["verified"] = False
        try:
            status_data = self.status()
            require(status_data["server_enabled"], "合法基线要求服务端开启。")
            reply = self.probe(
                NtpPacket(
                    version=4,
                    mode=3,
                    reference_id=b"TSSM",
                    transmit=pack_timestamp(time.time()),
                )
            )
            require(
                (reply.li, reply.stratum)
                == ((0, 1) if status_data.get("state") == "sync" else (3, 0)),
                "合法请求的服务端同步通告不符。",
            )
            self.server_access["verified"] = True
            evidence.update(passed=True, li=reply.li, stratum=reply.stratum)
            return reply
        except BaseException as error:
            evidence["reason"] = str(error)
            raise
        finally:
            self.recorder(evidence)

    def _receive_probe(
        self, probe_socket, raw_request, peer, started_at, timeout_seconds
    ):
        """UDP 丢包时重发；重发只改变收发次数，不改变证据结构。"""
        deadline = started_at + timeout_seconds
        for _attempt in range(PROBE_MAX_ATTEMPTS):
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                break
            probe_socket.settimeout(
                min(PROBE_RETRY_INTERVAL_SECONDS, remaining_seconds)
            )
            probe_socket.sendto(raw_request, peer)
            try:
                return probe_socket.recvfrom(65535)
            except (socket.timeout, ConnectionResetError):
                continue
        raise socket.timeout("探针在截止时间内未收到响应。")

    def probe(
        self,
        packet=None,
        expected_reply=True,
        timeout_seconds=None,
        device_ip=None,
    ):
        self.check_cancelled()
        target_ip = device_ip or self.settings["device_ip"]
        if (
            self.server_access is None
            or self.server_access["device_ip"] != target_ip
            or self.server_access["source_ip"] != self.settings["source_ip"]
        ):
            raise EnvironmentSetupError(
                "探针目标或源地址尚未完成服务端访问准备。"
            )
        if not expected_reply and not self.server_access["verified"]:
            raise EnvironmentSetupError("合法应答基线未通过，禁止不应答判定。")
        self.log_stage(
            "探测",
            "从测试电脑向交换机发送时间请求，"
            + ("预期收到合法应答。" if expected_reply else "预期不应答。"),
        )
        packet = packet or NtpPacket(
            mode=3, transmit=pack_timestamp(time.time())
        )
        raw_request = packet if isinstance(packet, bytes) else packet.encode()
        timeout_seconds = timeout_seconds or (2 if expected_reply else 3)
        device_clock_before = self.clock() if expected_reply else None
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe_socket:
            peer = (target_ip, 123)
            started_at = time.monotonic()
            try:
                probe_socket.bind((self.settings["source_ip"], 0))
                source = probe_socket.getsockname()
                if source[0] != self.settings["source_ip"]:
                    raise EnvironmentSetupError(
                        "探针实际绑定源地址与检查值不符。"
                    )
                probe_socket.settimeout(PROBE_RETRY_INTERVAL_SECONDS)
            except OSError as error:
                raise EnvironmentSetupError(
                    f"服务端探针绑定或发送失败：{error}"
                ) from error
            self.recorder(
                dict(
                    kind="probeRequest",
                    raw_hex=raw_request.hex(),
                    peer=list(peer),
                    source=list(source),
                    expected_reply=expected_reply,
                )
            )
            try:
                raw_reply, reply_peer = self._receive_probe(
                    probe_socket,
                    raw_request,
                    peer,
                    started_at,
                    timeout_seconds,
                )
            except (socket.timeout, ConnectionResetError):
                raw_reply = None
            if raw_reply is None:
                remaining_seconds = timeout_seconds - (
                    time.monotonic() - started_at
                )
                if remaining_seconds > 0:
                    time.sleep(remaining_seconds)
                self.recorder(
                    dict(
                        kind="probeNoReply",
                        peer=list(peer),
                        source=list(source),
                        expected_reply=expected_reply,
                        duration_seconds=time.monotonic() - started_at,
                    )
                )
                require(
                    not expected_reply,
                    f"设备服务端未在 {timeout_seconds:g} 秒内应答。",
                )
                return None
            self.recorder(
                dict(
                    kind="probeResponse",
                    raw_hex=raw_reply.hex(),
                    peer=list(reply_peer),
                    source=list(source),
                )
            )
            require(expected_reply, "设备不应应答的探针收到了响应。")
            require(
                reply_peer == peer and len(raw_reply) == 48,
                "服务端响应来源或长度不符。",
            )
            reply_packet = NtpPacket.decode(raw_reply)
            request_packet = NtpPacket.decode(raw_request)
            check_reply_header(reply_packet, request_packet, self.expectations)
            check_reply_timestamps(
                reply_packet, device_clock_before, time.monotonic()
            )
            self.recorder(
                dict(
                    kind="probeReply",
                    raw_hex=raw_reply.hex(),
                    peer=list(reply_peer),
                )
            )
            return reply_packet

    def restore(self):
        return self.recovery_manager.restore()

    def _restore(self):
        return self.recovery_manager._restore()

    def close(self):
        return self.recovery_manager.close()
