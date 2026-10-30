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

    def _receive(self, deadline, allow_login=False):
        self.partial_output = ""
        received_bytes = bytearray()
        last_page_count = 0
        while time.monotonic() < deadline:
            received_bytes.extend(
                self.connection.read(self.connection.in_waiting or 1)
            )
            output_text = clean_console_text(
                received_bytes.decode(self.encoding, errors="replace")
            )
            self.partial_output = output_text
            page_count = len(re.findall(r"--\s*[Mm]ore\s*--", output_text))
            if page_count > last_page_count:
                self.connection.write(b" ")
                last_page_count = page_count
            if allow_login and re.search(
                r"(?i)(?:login|username|password):\s*$", output_text
            ):
                return output_text
            last_line = output_text.rstrip().split("\n")[-1]
            parsed_prompt = parse_prompt(last_line)
            if parsed_prompt:
                self.current_prompt = parsed_prompt
                return output_text
        raise TimeoutError("等待串口响应和提示符超时。")

    def open(self):
        self.connection = serial.Serial(
            self.serial_port, self.baud_rate, timeout=0.03, write_timeout=2
        )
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
            started_at = time.monotonic()
            self.partial_output = ""
            output_text = ""
            command_error = None
            try:
                # Ctrl+U 清空 CLI 报错后保留的编辑行。
                self.connection.write(
                    b"\x15" + command_text.encode(self.encoding) + b"\r"
                )
                output_text = self._receive(
                    started_at + (timeout_seconds or self.timeout_seconds)
                )
                if not expect_error and ERROR_EXPRESSION.search(output_text):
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
