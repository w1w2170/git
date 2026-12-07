"""管理员检查、提权和测试菜单启动入口。"""

import argparse
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes

from libraries.device.settings import PROJECT_ROOT
from libraries.errors import EnvironmentSetupError

MINIMUM_PYTHON = (3, 12)


def is_administrator():
    return os.name == "nt" and bool(ctypes.windll.shell32.IsUserAnAdmin())


def check_python_version():
    """依赖与文档都以 3.12 为最低版本，低于它直接拒绝启动。"""
    if sys.version_info < MINIMUM_PYTHON:
        current = ".".join(str(part) for part in sys.version_info[:3])
        raise EnvironmentSetupError(
            f"需要 Python {MINIMUM_PYTHON[0]}.{MINIMUM_PYTHON[1]} 或更高版本，"
            f"当前为 {current}。"
        )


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


def final_exit_code(completion):
    """把本轮收尾结论转成进程退出码，供 runTests.cmd 与 CI 判断。"""
    if not completion:
        return 0
    exit_code = int(completion.get("exit_code") or 0)
    if exit_code == 0 and not completion.get("success", True):
        return 1
    return exit_code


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
        check_python_version()
        if not is_administrator():
            elevate_launcher()
            return 0
        os.chdir(PROJECT_ROOT)
        from libraries.execution.menu import open_launcher

        return final_exit_code(open_launcher())
    except Exception as error:
        print(
            f"测试入口启动失败：{error}\n"
            "请按 docs/setup.md 检查 Python、依赖和 Tcl/Tk 安装。",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
