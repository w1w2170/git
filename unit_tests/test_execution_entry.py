"""验证管理员提权和 Windows 启动文件，不触发真实 UAC。"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from libraries.errors import EnvironmentSetupError
from libraries.execution.entry import (
    check_python_version,
    elevate_launcher,
    final_exit_code,
)


class ElevationTests(unittest.TestCase):
    @patch("libraries.execution.entry.ctypes.windll", create=True)
    def test_elevation_launches_menu_with_same_interpreter(self, windll):
        import sys

        windll.shell32.ShellExecuteW.return_value = 42
        elevate_launcher()
        call_arguments = windll.shell32.ShellExecuteW.call_args.args
        self.assertEqual(call_arguments[1:3], ("runas", sys.executable))
        self.assertIn("libraries.execution.entry", call_arguments[3])

    @patch("libraries.execution.entry.ctypes.windll", create=True)
    def test_cancelled_elevation_does_not_start_another_run(self, windll):
        windll.shell32.ShellExecuteW.return_value = 5
        with self.assertRaisesRegex(OSError, "取消 UAC"):
            elevate_launcher()
        windll.shell32.ShellExecuteW.assert_called_once()


@unittest.skipUnless(os.name == "nt", "CMD 启动文件仅在 Windows 验证。")
class StartupFileTests(unittest.TestCase):
    def test_cmd_finds_project_from_another_directory_and_passes_no_test_flags(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory_name:
            temporary_root = Path(directory_name)
            fixture_root = temporary_root / "project with spaces"
            fixture_root.mkdir()
            launcher_path = fixture_root / "runTests.cmd"
            shutil.copyfile(
                Path(__file__).resolve().parents[1] / "runTests.cmd",
                launcher_path,
            )
            (fixture_root / "python.cmd").write_text(
                (
                    "@echo off\n"
                    "echo LAUNCHER_STUB\n"
                    "echo %cd%\n"
                    "echo %*\n"
                    "exit /b 0\n"
                ),
                encoding="ascii",
            )
            result = subprocess.run(
                [
                    os.environ.get("COMSPEC", "cmd.exe"),
                    "/d",
                    "/c",
                    "call",
                    str(launcher_path),
                ],
                cwd=temporary_root,
                capture_output=True,
                encoding="utf-8",
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(str(fixture_root), result.stdout)
            self.assertIn(
                "-X utf8 -m libraries.execution.entry", result.stdout
            )


class ExitCodeTests(unittest.TestCase):
    """保护 runTests.cmd 与 CI 能拿到本轮真实结论。"""

    def test_completion_exit_code_is_propagated(self):
        self.assertEqual(
            final_exit_code({"exit_code": 203, "success": False}), 203
        )

    def test_no_run_returns_zero(self):
        self.assertEqual(final_exit_code(None), 0)

    def test_unsuccessful_run_never_exits_zero(self):
        self.assertEqual(
            final_exit_code({"exit_code": 0, "success": False}), 1
        )

    def test_successful_run_keeps_zero(self):
        self.assertEqual(final_exit_code({"exit_code": 0, "success": True}), 0)


class PythonVersionTests(unittest.TestCase):
    def test_older_python_is_rejected(self):
        with patch("libraries.execution.entry.sys.version_info", (3, 11, 9)):
            with self.assertRaisesRegex(EnvironmentSetupError, "3.12"):
                check_python_version()

    def test_minimum_python_is_accepted(self):
        with patch("libraries.execution.entry.sys.version_info", (3, 12, 0)):
            check_python_version()
