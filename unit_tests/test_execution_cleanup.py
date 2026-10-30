"""保护恢复状态误报：缺失记录、历史失败和套件关闭异常不能显示成功。"""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

from libraries.errors import CleanupError, EnvironmentSetupError
from libraries.execution.catalog import discover_tests
from libraries.execution.runner import collect_cleanup_summary, run_selected
from libraries.execution.specialties import Specialty
from libraries.run_evidence import update_run_metadata
from libraries.sntp.library import SntpLibrary


class CleanupSummaryTests(unittest.TestCase):
    def test_missing_or_invalid_record_never_reports_success(self):
        with tempfile.TemporaryDirectory() as directory_name:
            output_root = Path(directory_name)
            summary_path = output_root / "specialties/sntp/cleanupSummary.json"
            summary_path.parent.mkdir(parents=True)
            for content in (None, "{", "[]", '{"status": "passed"}'):
                with self.subTest(content=content):
                    if content is not None:
                        summary_path.write_text(content, encoding="utf-8")
                    summary = collect_cleanup_summary(
                        output_root, True, [], ("sntp",)
                    )
                    self.assertEqual(summary["status"], "unknown")

    def test_teardown_failure_overrides_recorded_success(self):
        with tempfile.TemporaryDirectory() as directory_name:
            output_root = Path(directory_name)
            summary_path = output_root / "specialties/sntp/cleanupSummary.json"
            summary_path.parent.mkdir(parents=True)
            summary_path.write_text(
                json.dumps(dict(status="passed", errors=[])),
                encoding="utf-8",
            )
            summary = collect_cleanup_summary(
                output_root, True, ["模拟系统服务恢复失败"], ("sntp",)
            )
            self.assertEqual(summary["status"], "failed")
            self.assertIn("模拟系统服务恢复失败", summary["errors"])


class HardwareCleanupTests(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.output_root = Path(temporary_directory.name)
        self.library = SntpLibrary()
        self.rig = Mock()
        self.rig.recorder.output_root = self.output_root
        self.rig.close.return_value = []
        self.library.rig = self.rig
        self.library.owner_suite = "所属套件"
        self.library.variable = Mock(return_value="所属套件")

    def summary(self):
        summary_path = (
            self.output_root / "specialties/sntp/cleanupSummary.json"
        )
        return json.loads(summary_path.read_text(encoding="utf-8"))

    def test_prior_cleanup_failure_survives_successful_final_close(self):
        self.library.results = [dict(cleanup_errors=["模拟配置恢复失败"])]
        with self.assertRaises(CleanupError):
            self.library.close_hardware()
        self.rig.close.assert_called_once()
        self.assertIsNone(self.library.rig)
        self.assertEqual(self.summary()["status"], "failed")
        self.assertIn("模拟配置恢复失败", self.summary()["errors"])

    def test_preparation_restore_exception_survives_successful_final_close(
        self,
    ):
        variables = {
            "hardware_enabled": True,
            "SUITE NAME": "所属套件",
            "OUTPUT DIR": self.output_root,
        }
        self.library.rig = None
        self.library.variable.side_effect = lambda name, default=None: (
            variables.get(name, default)
        )
        self.rig.restore.side_effect = OSError("模拟恢复证据写入失败")
        with (
            patch("libraries.sntp.library.validate_settings", return_value={}),
            patch("libraries.sntp.library.ScenarioRig", return_value=self.rig),
        ):
            with self.assertRaises(EnvironmentSetupError):
                self.library.prepare_hardware()
        with self.assertRaises(CleanupError):
            self.library.close_hardware()
        self.assertEqual(self.summary()["status"], "failed")
        self.assertIn("模拟恢复证据写入失败", self.summary()["errors"][0])

    def test_close_exception_is_recorded_as_cleanup_failure(self):
        self.rig.close.side_effect = OSError("模拟串口关闭失败")
        with self.assertRaises(OSError):
            self.library.close_hardware()
        self.assertEqual(self.summary()["status"], "failed")
        self.assertIn("模拟串口关闭失败", self.summary()["errors"][0])


class MultipleSpecialtyCleanupTests(unittest.TestCase):
    def run_fixture(
        self,
        root,
        second_status,
        second_action="No Operation",
        selected_tags=("sntp", "fixture"),
    ):
        """真实运行两个离线专项，检查执行器不会只信最后一份清理记录。"""
        modules = {}
        specialties = []
        for tag, status in (("sntp", "passed"), ("fixture", second_status)):
            suite_root = root / "tests" / tag
            suite_root.mkdir(parents=True)
            record = json.dumps(dict(status=status, errors=[]))
            if status == "invalid":
                record = "{"
            action = second_action if tag == "fixture" else "No Operation"
            (suite_root / "cases.robot").write_text(
                "*** Settings ***\nLibrary    OperatingSystem\n"
                "Suite Teardown    Write Cleanup\n"
                f"Test Tags    hardware    {tag}\n"
                "*** Test Cases ***\n离线专项\n"
                f"    [Tags]    id:{tag}.fixture.cleanup\n"
                f"    {action}\n*** Keywords ***\nWrite Cleanup\n"
                "    Create File    ${OUTPUT DIR}/cleanupSummary.json"
                '    {"status": "passed", "errors": []}\n'
                + (
                    "    Create Directory    ${OUTPUT DIR}/specialties/"
                    f"{tag}\n"
                    "    Create File    ${OUTPUT DIR}/specialties/"
                    f"{tag}/cleanupSummary.json    {record}\n"
                    if status != "missing"
                    else ""
                ),
                encoding="utf-8",
            )
            module = ModuleType(f"fixture_preparation_{tag}")

            def prepare(output_root, project_root, specialty=tag):
                update_run_metadata(
                    output_root,
                    project_directory=project_root,
                    specialty=specialty,
                    settings=dict(source=specialty),
                    setting_fields=("source",),
                )
                return []

            module.prepare = prepare
            modules[module.__name__] = module
            specialties.append(Specialty(tag, tag, module.__name__))
        entries = discover_tests(root / "tests")
        with (
            patch.dict("sys.modules", modules),
            patch("libraries.execution.runner.PROJECT_ROOT", root),
            patch("libraries.execution.specialties.SPECIALTIES", specialties),
        ):
            return run_selected(
                entries,
                [
                    entry.test_id
                    for entry in entries
                    if entry.tags.intersection(selected_tags)
                ],
                lambda event: None,
                threading.Event(),
                root / "output",
            )

    def test_all_specialties_keep_settings_and_cleanup_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            completion = self.run_fixture(root, "passed")
            self.assertEqual(completion["exit_code"], 0)
            self.assertTrue(completion["success"])
            self.assertEqual(
                completion["counts"], dict(PASS=2, FAIL=0, SKIP=0)
            )
            for tag in ("sntp", "fixture"):
                self.assertEqual(
                    completion["cleanup"]["specialties"][tag]["status"],
                    "passed",
                )
            metadata = json.loads(
                (root / "output/runMetadata.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                {
                    tag: value["settings"]["source"]
                    for tag, value in metadata["specialties"].items()
                },
                dict(sntp="sntp", fixture="fixture"),
            )
            summary = json.loads(
                (root / "output/cleanupSummary.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(summary, completion["cleanup"])

    def test_missing_invalid_or_failed_specialty_cannot_return_success(self):
        """即使所有业务通过且根目录有成功记录，任一专项缺证仍须非零。"""
        for status in ("missing", "invalid", "failed"):
            with (
                self.subTest(status=status),
                tempfile.TemporaryDirectory() as directory,
            ):
                completion = self.run_fixture(Path(directory), status)
                self.assertEqual(
                    completion["counts"], dict(PASS=2, FAIL=0, SKIP=0)
                )
                self.assertNotEqual(completion["exit_code"], 0)
                self.assertFalse(completion["success"])
                self.assertEqual(
                    completion["cleanup"]["status"],
                    "failed" if status == "failed" else "unknown",
                )
                self.assertEqual(
                    completion["cleanup"]["specialties"]["sntp"]["status"],
                    "passed",
                )

    def test_skipped_dataset_is_not_overall_success(self):
        """清理全部成功仍不能把未覆盖的数据集算成整轮通过。"""
        with tempfile.TemporaryDirectory() as directory:
            completion = self.run_fixture(
                Path(directory), "passed", "Skip    模拟未覆盖"
            )
            self.assertEqual(completion["exit_code"], 0)
            self.assertEqual(completion["cleanup"]["status"], "passed")
            self.assertEqual(
                completion["counts"], dict(PASS=1, FAIL=0, SKIP=1)
            )
            self.assertFalse(completion["success"])

    def test_unselected_specialty_does_not_require_cleanup_proof(self):
        """未选中的专项不执行准备，也不能因其无清理记录阻止选中项。"""
        with tempfile.TemporaryDirectory() as directory:
            completion = self.run_fixture(
                Path(directory), "missing", selected_tags=("sntp",)
            )
            self.assertTrue(completion["success"])
            self.assertEqual(
                completion["counts"], dict(PASS=1, FAIL=0, SKIP=0)
            )
            self.assertEqual(
                set(completion["cleanup"]["specialties"]), {"sntp"}
            )
