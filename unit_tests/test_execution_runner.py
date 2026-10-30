"""离线集成检查：工作线程实际执行临时 Robot 套件并生成结果。"""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from libraries.errors import EnvironmentSetupError
from libraries.execution.catalog import discover_tests
from libraries.execution.runner import run_selected


class RunnerTests(unittest.TestCase):
    def test_threaded_robot_run_selects_literal_names_and_produces_reports(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory_name:
            temporary_root = Path(directory_name)
            fixture_root = temporary_root / "tests/sntp"
            fixture_root.mkdir(parents=True)
            (temporary_root / "config").mkdir()
            (temporary_root / "config/lab_local.py").write_text(
                'SERIAL_PORT = "loop://"\n'
                'SOURCE_IP = "192.168.2.10"\n'
                'SECONDARY_SOURCE_IP = "192.168.2.11"\n'
                'DEVICE_IP = "192.168.2.254"\n'
                'BROADCAST_ADDRESS = "192.168.2.255"\n'
                "ORIGINATE_COMPATIBLE = False\n",
                encoding="utf-8",
            )
            (fixture_root / "__init__.robot").write_text(
                "*** Settings ***\n"
                "Suite Setup    Set Suite Variable    ${parent_ready}"
                "    yes    children=True\n"
                "Suite Teardown    Restore Fixture\n"
                "Library    OperatingSystem\n"
                "*** Keywords ***\nRestore Fixture\n"
                "    Create File    "
                + (temporary_root / "restored.txt").as_posix()
                + "    restored\n"
                "    Create Directory    ${OUTPUT DIR}/specialties/sntp\n"
                "    Create File    ${OUTPUT DIR}/specialties/sntp/"
                "cleanupSummary.json"
                '    {"status": "passed", "errors": []}\n',
                encoding="utf-8",
            )
            (fixture_root / "cases.robot").write_text(
                "*** Settings ***\n"
                "Test Tags    hardware    sntp\n"
                "*** Test Cases ***\n"
                "literal_[1]?*\n"
                "    [Tags]    id:sntp.fixture.literal\n"
                "    Should Be Equal    ${parent_ready}    yes\n"
                "    Should Be Equal    ${serial_port}    loop://\n"
                "    Should Be Equal    ${source_ip}    192.168.2.10\n"
                "    Should Be Equal    ${originate_compatible}    False\n"
                "    Log To Console    CONSOLE_CAPTURED\n"
                "mustNotRun\n"
                "    [Tags]    id:sntp.fixture.unselected\n"
                "    Fail    不得执行未选择项\n",
                encoding="utf-8",
            )
            entries = discover_tests(temporary_root / "tests")
            events = []
            output_root = temporary_root / "result"
            with (
                patch(
                    "libraries.execution.runner.PROJECT_ROOT", temporary_root
                ),
                patch("libraries.lab_settings.PROJECT_ROOT", temporary_root),
                patch("libraries.sntp.execution.require_credentials"),
            ):
                worker_thread = threading.Thread(
                    target=run_selected,
                    args=(
                        entries,
                        [entries[0].test_id],
                        events.append,
                        threading.Event(),
                        output_root,
                    ),
                )
                worker_thread.start()
                worker_thread.join(timeout=20)
            self.assertFalse(worker_thread.is_alive())
            completion = json.loads(
                (output_root / "completion.json").read_text(encoding="utf-8")
            )
            self.assertEqual(completion["exit_code"], 0, events)
            self.assertEqual(
                completion["counts"], dict(PASS=1, FAIL=0, SKIP=0)
            )
            metadata = json.loads(
                (output_root / "runMetadata.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(metadata["code"]["source_sha256"]), 64)
            settings = metadata["specialties"]["sntp"]["settings"]
            self.assertEqual(settings["serial_port"], "loop://")
            self.assertEqual(settings["source_ip"], "192.168.2.10")
            self.assertIs(settings["originate_compatible"], False)
            self.assertTrue(completion["success"])
            self.assertTrue((output_root / "report.html").is_file())
            self.assertTrue((temporary_root / "restored.txt").is_file())
            self.assertIn(
                "CONSOLE_CAPTURED",
                (output_root / "console.txt").read_text(encoding="utf-8"),
            )
            selection = json.loads(
                (output_root / "selection.json").read_text(encoding="utf-8")
            )
            self.assertEqual(selection[1]["selection"], "notSelected")
            self.assertEqual(
                sum(event["kind"] == "testStarted" for event in events), 1
            )
            self.assertEqual(
                [
                    event["test_id"]
                    for event in events
                    if event["kind"] in ("testStarted", "testEnded")
                ],
                [entries[0].test_id] * 2,
            )
            self.assertEqual(events[-1]["kind"], "runEnded")

    @patch(
        "libraries.sntp.execution.load_hardware_settings",
        side_effect=EnvironmentSetupError("缺少第二源"),
    )
    @patch("robot.run")
    def test_missing_required_configuration_never_runs_robot(
        self, run_robot, load_settings
    ):
        entries = discover_tests()
        with tempfile.TemporaryDirectory() as directory_name:
            completion = run_selected(
                entries,
                [entries[0].test_id],
                Mock(),
                threading.Event(),
                Path(directory_name) / "result",
            )
            self.assertEqual(completion["outcome"], "environmentFailure")
            self.assertEqual(completion["cleanup"]["status"], "notRequired")
            run_robot.assert_not_called()

    @patch("robot.run")
    def test_stop_before_preflight_does_not_run_robot(self, run_robot):
        entries = discover_tests()
        stop_event = threading.Event()
        stop_event.set()
        with tempfile.TemporaryDirectory() as directory_name:
            completion = run_selected(
                entries,
                [entries[0].test_id],
                Mock(),
                stop_event,
                Path(directory_name) / "result",
            )
            self.assertEqual(completion["outcome"], "cancelled")
            self.assertFalse(completion["success"])
            self.assertEqual(completion["cleanup"]["status"], "notRequired")
            run_robot.assert_not_called()
