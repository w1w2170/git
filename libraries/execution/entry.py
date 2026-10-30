"""管理员检查、提权和测试菜单启动入口。"""

import argparse
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes

from libraries.device.settings import PROJECT_ROOT
from libraries.errors import EnvironmentSetupError


def is_administrator():
    return os.name == "nt" and bool(ctypes.windll.shell32.IsUserAnAdmin())


def elevate_launcher():
    """普通双击时只提权一次；右键管理员启动时沿用当前令牌。"""
    child_arguments = subprocess.list2cmdline(
        ["-X", "utf8", "-m", "libraries.execution.entry"]
    )
    shell_execute = ctypes.windll.shell32.ShellExecuteW
    shell_execute.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    shell_execute.restype = ctypes.c_void_p
    result_code = shell_execute(
        None,
        "runas",
        sys.executable,
        child_arguments,
        str(PROJECT_ROOT),
        1,
    )
    if not result_code or result_code <= 32:
        raise OSError(
            (
                "未能取得管理员权限，可能已取消 UAC。可右"
                "键 runTests.cmd 选择“以管理员身份运行”。"
            )
        )


def main():
    parser = argparse.ArgumentParser(
        description=(
            "打开硬件测试菜单，默认全选，可按需取消。"
            "日常运行请使用 runTests.cmd。"
        )
    )
    parser.parse_args()
    try:
        if os.name != "nt":
            raise EnvironmentSetupError("当前硬件启动菜单仅支持 Windows。")
        if not is_administrator():
            elevate_launcher()
            return 0
        os.chdir(PROJECT_ROOT)
        from libraries.execution.menu import open_launcher

        open_launcher()
        return 0
    except Exception as error:
        print(
            f"测试入口启动失败：{error}\n"
            "请按 docs/setup.md 检查 Python、依赖和 Tcl/Tk 安装。",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
