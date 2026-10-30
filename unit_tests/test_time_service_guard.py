"""验证 W32Time 归属检查和原运行状态恢复，系统服务操作使用模拟。"""

import json
import unittest
from unittest.mock import patch

from libraries.errors import EnvironmentSetupError
from libraries.sntp.environment import TimeServiceGuard


class TimeServiceGuardTests(unittest.TestCase):
    @patch("libraries.sntp.environment.os.name", "nt")
    @patch("libraries.sntp.environment.run_power_shell")
    def test_service_restart_only_when_stopped_by_this_run(
        self, run_power_shell
    ):
        run_power_shell.return_value = json.dumps(
            dict(
                service=dict(State="Running", ProcessId=12),
                ports=[dict(OwningProcess=12)],
            )
        )
        guard = TimeServiceGuard()
        guard.prepare()
        self.assertTrue(guard.stopped_by_this_run)
        guard.restore()
        self.assertFalse(guard.stopped_by_this_run)
        self.assertIn("Start-Service", run_power_shell.call_args.args[0])
        prior_calls = run_power_shell.call_count
        guard.restore()
        self.assertEqual(run_power_shell.call_count, prior_calls)

    @patch("libraries.sntp.environment.os.name", "nt")
    @patch("libraries.sntp.environment.run_power_shell")
    def test_unknown_port_owner_is_never_stopped(self, run_power_shell):
        run_power_shell.return_value = json.dumps(
            dict(
                service=dict(State="Running", ProcessId=12),
                ports=[dict(OwningProcess=99)],
            )
        )
        with self.assertRaises(EnvironmentSetupError):
            TimeServiceGuard().prepare()
        self.assertEqual(run_power_shell.call_count, 1)
