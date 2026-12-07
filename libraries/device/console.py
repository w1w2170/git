"""串口登录和逐条命令执行，兼容配置修改星号及各类 CLI 视图。"""

import re
import threading
import time

import serial

from libraries.device.settings import (
    CONSOLE_BAUD_RATE,
    CONSOLE_ENCODING,
    read_credentials,
)
from libraries.errors import CommunicationError, DeviceCommandError

PROMPT_EXPRESSION = re.compile(
    r"^\*?(?P<hostname>[A-Za-z0-9_.:/-]+)\*?"
    r"(?P<context>\([^()\r\n]*\))?\*?"
    r"(?P<suffix>[#>])\*?[ \t]*$"
)
ANSI_EXPRESSION = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
ERROR_EXPRESSION = re.compile(
    r"(?im)^\s*(?:%\s*)?(?:invalid\b|unknown command\b|unrecognized\b"
    r"|incomplete\b|ambiguous\b|error\b)"
    r"|(?im:^.*\b(?:invalid ip|conflict to host ip|command not found"
    r"|syntax error)\b.*$)"
)


def clean_console_text(raw_text):
    return (
        ANSI_EXPRESSION.sub("", raw_text)
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )


def parse_prompt(line_text):
    prompt_match = PROMPT_EXPRESSION.fullmatch(line_text.strip())
    if not prompt_match:
        return None
    context = prompt_match.group("context")
    view = "config" if context else "exec"
    if (
        not context
        and prompt_match.group("hostname") == "debug"
        and prompt_match.group("suffix") == ">"
    ):
        view = "debug"
    return dict(
        hostname=prompt_match.group("hostname"),
        view=view,
        context=context,
        privileged=prompt_match.group("suffix") == "#",
    )


def _error_prompt(line_text, command_text):
    """仅移除本次命令的完整编辑行，不放宽普通提示符的格式。"""
    line_text = line_text.rstrip(" \t\x07")
    parsed_prompt = parse_prompt(line_text)
    if parsed_prompt:
        return parsed_prompt
    if command_text and line_text.endswith(command_text):
        prefix = line_text[: -len(command_text)]
        if prefix.endswith((" ", "\t")):
            return parse_prompt(prefix)
    return None


class SwitchConsole:
    def __init__(self, serial_port, timeout_seconds=5, recorder=None):
        self.serial_port = serial_port
        self.baud_rate = CONSOLE_BAUD_RATE
        self.encoding = CONSOLE_ENCODING
        self.timeout_seconds = timeout_seconds
        self.recorder = recorder
        self.connection = None
        self.current_prompt = None
        self.console_lock = threading.RLock()
        self.credentials = read_credentials()
        self.partial_output = ""
        self.prompt_recovery = None
        self.prompt_recovery_failed = False

    def _read_output(self, received_bytes):
        received_bytes.extend(
            self.connection.read(self.connection.in_waiting or 1)
        )
        self.partial_output = clean_console_text(
            received_bytes.decode(self.encoding, errors="replace")
        )
        return self.partial_output

    @staticmethod
    def _echo_end(output_text, command_text):
        """返回命令回显行之后的偏移；没有回显时返回 0。"""
        if not command_text:
            return 0
        position = output_text.find(command_text)
        if position < 0:
            return 0
        line_end = output_text.find("\n", position)
        return 0 if line_end < 0 else line_end + 1

    def _drain_pending(self, settle_seconds=0.15, limit_seconds=0.5):
        """发送前取走滞留的旧输出，交给本次命令作为前置上下文。

        旧输出里可能还有上一条命令的迟到回显；把它当作本次应答的开头
        会误判命令已完成，所以只归档不丢弃。
        """
        stop_at = time.monotonic() + limit_seconds
        quiet_at = time.monotonic() + settle_seconds
        pending = bytearray()
        while time.monotonic() < stop_at:
            waiting = self.connection.in_waiting or 0
            if not isinstance(waiting, int):
                waiting = 0
            if waiting:
                chunk = self.connection.read(waiting)
                if isinstance(chunk, (bytes, bytearray)):
                    pending.extend(chunk)
                quiet_at = time.monotonic() + settle_seconds
                continue
            if time.monotonic() >= quiet_at:
                break
            time.sleep(0.01)
        return bytes(pending)

    def _prompt_ready(self, parsed_prompt, output_text, command_text):
        """提示符只有在本次命令回显之后出现，才算本次命令结束。

        从 debug 视图切回执行视图时提示符名称会变化，因此只校验
        先后顺序，不比对提示符内容。
        """
        if command_text is None:
            return True
        return self._echo_end(output_text, command_text) > 0

    def _restore_error_prompt(self, deadline, received_bytes):
        """空行恢复复用原截止时间，迟到回显继续归属当前命令。"""
        recovery_start = len(received_bytes)
        self.prompt_recovery = "started"
        try:
            if time.monotonic() < deadline:
                self.connection.write(b"\x15\r")
            while time.monotonic() < deadline:
                output_text = self._read_output(received_bytes)
                recovery_text = clean_console_text(
                    received_bytes[recovery_start:].decode(
                        self.encoding, errors="replace"
                    )
                )
                # 旧提示符后的编辑行可能迟到，须等待空行产生的新换行。
                if "\n" not in recovery_text:
                    continue
                last_line = recovery_text.rsplit("\n", 1)[-1]
                parsed_prompt = parse_prompt(last_line)
                if parsed_prompt and parsed_prompt == self.current_prompt:
                    self.current_prompt = parsed_prompt
                    self.prompt_recovery = "passed"
                    return output_text
            raise CommunicationError("设备拒绝命令后恢复空输入行超时。")
        finally:
            if self.prompt_recovery != "passed":
                self.prompt_recovery = "failed"
                self.prompt_recovery_failed = True

    def _receive(
        self, deadline, allow_login=False, command_text=None, initial_bytes=b""
    ):
        self.partial_output = ""
        received_bytes = bytearray(initial_bytes)
        if received_bytes:
            self.partial_output = clean_console_text(
                received_bytes.decode(self.encoding, errors="replace")
            )
        last_page_count = 0
        error_seen = False
        while time.monotonic() < deadline:
            output_text = self._read_output(received_bytes)
            page_count = len(re.findall(r"--\s*[Mm]ore\s*--", output_text))
            if page_count > last_page_count:
                self.connection.write(b" ")
                last_page_count = page_count
            if allow_login and re.search(
                r"(?i)(?:login|username|password):\s*$", output_text
            ):
                return output_text
            last_line = output_text.rstrip().split("\n")[-1]
            # 只检查已换行的完整行，避免将 InvalidSmacPktRx 的分批前缀
            # Invalid 锁存为设备错误。
            complete_lines = output_text.rpartition("\n")[0]
            checked_text = complete_lines[
                self._echo_end(complete_lines, command_text) :
            ]
            error_seen = error_seen or bool(
                command_text is not None
                and ERROR_EXPRESSION.search(checked_text)
            )
            if error_seen:
                parsed_prompt = _error_prompt(last_line, command_text)
                if parsed_prompt and parsed_prompt == self.current_prompt:
                    return self._restore_error_prompt(deadline, received_bytes)
                continue
            parsed_prompt = parse_prompt(last_line)
            if parsed_prompt and self._prompt_ready(
                parsed_prompt, output_text, command_text
            ):
                self.current_prompt = parsed_prompt
                return output_text
        if error_seen:
            self.prompt_recovery = "failed"
            self.prompt_recovery_failed = True
            raise CommunicationError("设备拒绝命令后未收到匹配的提示符。")
        raise TimeoutError("等待串口响应和提示符超时。")

    def open(self):
        self.connection = serial.Serial(
            self.serial_port, self.baud_rate, timeout=0.03, write_timeout=2
        )
        self.prompt_recovery = None
        self.prompt_recovery_failed = False
        try:
            self.connection.write(b"\x15\r")
            output_text = self._receive(
                time.monotonic() + self.timeout_seconds, allow_login=True
            )
            if re.search(r"(?i)(?:login|username):\s*$", output_text):
                self.connection.write(
                    self.credentials[0].encode(self.encoding) + b"\r"
                )
                output_text = self._receive(
                    time.monotonic() + self.timeout_seconds, allow_login=True
                )
            if re.search(r"(?i)password:\s*$", output_text):
                self.connection.write(
                    self.credentials[1].encode(self.encoding) + b"\r"
                )
                self._receive(time.monotonic() + self.timeout_seconds)
            if self.current_prompt and self.current_prompt["view"] == "debug":
                self.execution_view()
            if (
                not self.current_prompt
                or not self.current_prompt["privileged"]
            ):
                raise CommunicationError(
                    "未进入已授权的特权 CLI，不能执行配置测试。"
                )
            return self
        except BaseException:
            self.close()
            raise

    def execute(self, command_text, expect_error=False, timeout_seconds=None):
        if "\n" in command_text or "\r" in command_text:
            raise ValueError("每次只允许发送一条命令。")
        if (
            command_text.strip() == "exit"
            and self.current_prompt["view"] != "config"
        ):
            raise ValueError("禁止在执行视图发送 exit，以免退出会话。")
        with self.console_lock:
            if self.prompt_recovery_failed:
                raise CommunicationError(
                    "串口提示符恢复失败，禁止继续发送命令。"
                )
            started_at = time.monotonic()
            self.partial_output = ""
            self.prompt_recovery = None
            output_text = ""
            command_error = None
            try:
                # Ctrl+U 清空 CLI 报错后保留的编辑行。
                pending_bytes = self._drain_pending()
                self.connection.write(
                    b"\x15" + command_text.encode(self.encoding) + b"\r"
                )
                output_text = self._receive(
                    started_at + (timeout_seconds or self.timeout_seconds),
                    command_text=command_text,
                    initial_bytes=pending_bytes,
                )
                response_text = output_text[
                    self._echo_end(output_text, command_text) :
                ]
                if not expect_error and ERROR_EXPRESSION.search(response_text):
                    raise DeviceCommandError(
                        f"设备拒绝命令：{self.redact(command_text)}"
                    )
                return output_text
            except BaseException as error:
                command_error = error
                if isinstance(error, serial.SerialException):
                    raise CommunicationError("串口命令收发失败。") from error
                raise
            finally:
                if self.recorder:
                    self.recorder(
                        dict(
                            kind="console",
                            command=self.redact(command_text),
                            output=self.redact(
                                output_text or self.partial_output
                            ),
                            monotonic=started_at,
                            duration_seconds=time.monotonic() - started_at,
                            completed=command_error is None,
                            error_type=(
                                type(command_error).__name__
                                if command_error
                                else None
                            ),
                            **(
                                dict(prompt_recovery=self.prompt_recovery)
                                if self.prompt_recovery is not None
                                else {}
                            ),
                        )
                    )

    def redact(self, text):
        for value in sorted(self.credentials, key=len, reverse=True):
            if value:
                text = text.replace(value, "[已隐藏]")
        return text

    def execution_view(self):
        if self.current_prompt["view"] == "debug":
            self.execute("top")
        elif self.current_prompt["view"] == "config":
            self.execute("exit")
        if (
            self.current_prompt["view"] != "exec"
            or not self.current_prompt["privileged"]
        ):
            raise CommunicationError("无法进入执行视图。")

    def configuration_view(self):
        if self.current_prompt["view"] != "config":
            self.execute("configure terminal")
        if self.current_prompt["view"] != "config":
            raise CommunicationError("无法进入配置视图。")

    def query(self, command_text, timeout_seconds=None):
        prefix_text = "do " if self.current_prompt["view"] == "config" else ""
        return self.execute(
            prefix_text + command_text, timeout_seconds=timeout_seconds
        )

    def configure(self, command_texts):
        self.configuration_view()
        for command_text in command_texts:
            self.execute(command_text)

    def close(self):
        if self.connection:
            self.connection.close()
            self.connection = None
