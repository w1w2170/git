"""仅管理已确认占用 UDP 123 的 W32Time，不操作未知进程或防火墙。"""

import json
import os
import subprocess

from libraries.errors import EnvironmentSetupError


def run_power_shell(script_text):
    script_text = (
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        + script_text
    )
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script_text,
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    if result.returncode:
        raise EnvironmentSetupError(
            f"Windows 环境操作失败：{result.stderr.strip()}"
        )
    return result.stdout.strip()


class TimeServiceGuard:
    def __init__(self, recorder=None):
        self.recorder = recorder
        self.stopped_by_this_run = False

    def prepare(self):
        if os.name != "nt":
            return
        state_text = run_power_shell(
            "$ErrorActionPreference='Stop'; "
            "$service=Get-CimInstance Win32_Service "
            "-Filter \"Name='W32Time'\"; "
            "$ports=@(Get-NetUDPEndpoint -LocalPort 123 "
            "-ErrorAction SilentlyContinue); "
            "[pscustomobject]@{service=$service | "
            "Select-Object Name,State,ProcessId; "
            "ports=@($ports | Select-Object "
            "LocalAddress,LocalPort,OwningProcess)} | ConvertTo-Json -Depth 4"
        )
        state_data = json.loads(state_text)
        if self.recorder:
            self.recorder(dict(kind="timeServiceBefore", state=state_data))
        endpoints = state_data["ports"]
        if not endpoints:
            return
        service_data = state_data["service"]
        owner_ids = {endpoint["OwningProcess"] for endpoint in endpoints}
        if (
            not service_data
            or service_data["State"] != "Running"
            or owner_ids != {service_data["ProcessId"]}
        ):
            raise EnvironmentSetupError(
                f"UDP 123 被其他程序占用，PID={sorted(owner_ids)}；"
                "请手动处理。"
            )
        run_power_shell(
            "$ErrorActionPreference='Stop'; "
            "Stop-Service -Name W32Time -ErrorAction Stop"
        )
        self.stopped_by_this_run = True

    def restore(self):
        if self.stopped_by_this_run:
            run_power_shell(
                "$ErrorActionPreference='Stop'; "
                "Start-Service -Name W32Time -ErrorAction Stop"
            )
            self.stopped_by_this_run = False
            if self.recorder:
                self.recorder(
                    dict(kind="timeServiceRestored", service="W32Time")
                )
