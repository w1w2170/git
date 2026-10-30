"""验证无提交或无 Git 时仍能追溯代码，并排除凭据与个人配置。"""

import json
import tempfile
import unittest
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from unittest.mock import patch

from libraries.run_evidence import (
    collect_code_version,
    update_run_metadata,
    write_json,
)


class RunEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.project_directory = Path(temporary_directory.name)
        (self.project_directory / "libraries").mkdir()
        (self.project_directory / "config").mkdir()
        self.source_path = self.project_directory / "libraries/scenario.py"
        self.source_path.write_text("value = 1\n", encoding="utf-8")

    @patch("libraries.run_evidence._git_text", return_value=None)
    def test_digest_tracks_code_and_excludes_private_config(self, git_text):
        before = collect_code_version(self.project_directory)
        (self.project_directory / "config/consoleCredentials.json").write_text(
            '{"password":"fixtureSecret"}', encoding="utf-8"
        )
        (self.project_directory / "config/lab_local.py").write_text(
            'DEVICE_IP = "192.168.2.254"\n', encoding="utf-8"
        )
        self.assertEqual(
            collect_code_version(self.project_directory)["source_sha256"],
            before["source_sha256"],
        )
        self.source_path.write_text("value = 2\n", encoding="utf-8")
        after = collect_code_version(self.project_directory)
        self.assertNotEqual(after["source_sha256"], before["source_sha256"])
        self.assertIsNone(after["git_commit"])
        self.assertEqual(after["source_file_count"], 1)

    @patch(
        "libraries.run_evidence.subprocess.run", side_effect=FileNotFoundError
    )
    def test_missing_git_still_produces_source_identity(self, run_process):
        version = collect_code_version(self.project_directory)
        self.assertIsNone(version["git_commit"])
        self.assertIsNone(version["git_dirty"])
        self.assertEqual(len(version["source_sha256"]), 64)
        self.assertEqual(version["source_file_count"], 1)

    def test_git_commit_branch_and_dirty_status_are_recorded(self):
        values = {
            (
                "status",
                "--porcelain",
                "--untracked-files=normal",
            ): " M libraries/scenario.py",
            ("rev-parse", "--verify", "HEAD"): "a" * 40,
            ("symbolic-ref", "--quiet", "--short", "HEAD"): "main",
        }
        with patch(
            "libraries.run_evidence._git_text",
            side_effect=lambda root, args: values[tuple(args)],
        ):
            version = collect_code_version(self.project_directory)
        self.assertEqual(version["git_commit"], "a" * 40)
        self.assertEqual(version["git_branch"], "main")
        self.assertTrue(version["git_dirty"])

    @patch("libraries.run_evidence._git_text", return_value=None)
    def test_metadata_merge_retains_version_and_excludes_credentials(
        self, git_text
    ):
        output_directory = self.project_directory / "results/run"
        initial = update_run_metadata(
            output_directory,
            project_directory=self.project_directory,
            settings=dict(
                serial_port="COM8",
                baud_rate=115200,
                source_ip="192.0.2.10",
                username="fixtureUser",
                password="fixtureSecret",
                unused_setting="ignoredValue",
            ),
        )
        self.source_path.write_text("value = 99\n", encoding="utf-8")
        updated = update_run_metadata(
            output_directory,
            project_directory=self.project_directory,
            device=dict(
                model="TY_PA5745A", product_version="V99", build_info=None
            ),
            extensions=dict(
                sntp_expectations=dict(default_server_ip="192.168.1.3")
            ),
        )
        self.assertEqual(updated["code"], initial["code"])
        self.assertEqual(updated["started_utc"], initial["started_utc"])
        self.assertEqual(
            updated["settings"],
            dict(serial_port="COM8", baud_rate=115200, source_ip="192.0.2.10"),
        )
        self.assertEqual(updated["device"]["product_version"], "V99")
        self.assertEqual(
            updated["sntp_expectations"]["default_server_ip"], "192.168.1.3"
        )
        text = (output_directory / "runMetadata.json").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("fixtureUser", text)
        self.assertNotIn("fixtureSecret", text)
        self.assertNotIn("ignoredValue", text)

    def test_failed_atomic_replacement_preserves_previous_valid_summary(self):
        """磁盘写入或替换失败不能截断旧结果，临时文件也须被清理。"""
        target = self.project_directory / "caseResults.json"
        write_json(target, {"outcome": "passed"})
        previous = target.read_bytes()
        for operation in ("os.fsync", "os.replace"):
            with (
                self.subTest(operation=operation),
                patch(
                    "libraries.run_evidence." + operation,
                    side_effect=OSError("模拟磁盘失败"),
                ),
            ):
                with self.assertRaises(OSError):
                    write_json(target, {"outcome": "failed"})
            self.assertEqual(target.read_bytes(), previous)
            self.assertEqual(list(self.project_directory.glob("*.tmp")), [])
        write_json(target, {"outcome": "failed"})
        self.assertEqual(json.loads(target.read_text())["outcome"], "failed")

    def test_specialty_settings_and_extensions_do_not_overwrite_each_other(
        self,
    ):
        """两个专项使用同名参数时仍保留各自现场值，继续排除凭据。"""
        output_directory = self.project_directory / "output"
        for specialty in ("sntp", "fixture"):
            update_run_metadata(
                output_directory,
                project_directory=self.project_directory,
                specialty=specialty,
                settings=dict(source=specialty, password="fixtureSecret"),
                setting_fields=("source", "password"),
                extensions=dict(expectations=dict(mode=specialty)),
            )
        metadata = update_run_metadata(output_directory)
        for specialty in ("sntp", "fixture"):
            self.assertEqual(
                metadata["specialties"][specialty],
                dict(
                    settings=dict(source=specialty),
                    expectations=dict(mode=specialty),
                ),
            )
        self.assertNotIn("fixtureSecret", json.dumps(metadata))

    def test_metadata_records_installed_versions_and_keeps_initial_runtime(
        self,
    ):
        """安装版本须如实记录，后续合并不能改写运行起点。"""
        versions = {"robotframework": "fixture-version", "pyserial": "3.5"}

        def installed_version(name):
            if name not in versions:
                raise PackageNotFoundError(name)
            return versions[name]

        with patch(
            "libraries.run_evidence.version",
            side_effect=installed_version,
        ):
            first = update_run_metadata(
                self.project_directory / "output",
                project_directory=self.project_directory,
            )
        with patch(
            "libraries.run_evidence.version",
            side_effect=AssertionError,
        ):
            second = update_run_metadata(self.project_directory / "output")
        self.assertEqual(first["runtime"], second["runtime"])
        self.assertEqual(
            second["runtime"]["dependencies"],
            dict(versions, ruff=None),
        )
