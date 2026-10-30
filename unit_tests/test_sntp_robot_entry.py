"""实际运行 Robot，保护具名参数、硬件前校验和父子套件资源归属。"""

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, call, patch

from robot import run

from libraries.sntp.evidence import EvidenceRecorder


class RobotEntryTests(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.root = Path(temporary_directory.name)
        self.source = self.root / "sntp"
        self.source.mkdir()
        self.settings = (
            "*** Settings ***\n"
            "Library    libraries.sntp.library.SntpLibrary\n"
            "Suite Setup    准备 SNTP 硬件套件\n"
            "Suite Teardown    关闭 SNTP 硬件套件\n"
        )
        (self.source / "__init__.robot").write_text(
            self.settings, encoding="utf-8"
        )
        self.write_group("first", "client=on    server=off")
        self.write_group("second", "client=off    server=on")

    def write_group(self, name, switches):
        path = self.source / f"{name}.robot"
        path.write_text(
            self.settings + "Test Tags    hardware    sntp\n"
            "*** Test Cases ***\n中文标题\n"
            f"    [Tags]    id:sntp.fixture.{name}\n"
            "    验证 SNTP 交换机校时与对外应答开关    mode=unicast    "
            + switches
            + "\n",
            encoding="utf-8",
        )
        return path

    def run_robot(
        self,
        source,
        enabled,
        restore_errors=None,
        scenario_error=None,
    ):
        output_root = self.root / "output"
        output_root.mkdir(exist_ok=True)
        rig = Mock()
        rig.recorder = EvidenceRecorder(output_root)
        rig.restore.side_effect = restore_errors
        rig.restore.return_value = []
        rig.close.return_value = []
        rig.run_scenario.side_effect = scenario_error
        with (
            patch(
                "libraries.sntp.library.ScenarioRig", return_value=rig
            ) as rig_type,
            patch(
                "libraries.sntp.library.validate_settings", return_value={}
            ) as validate_settings,
        ):
            exit_code = run(
                str(source),
                variable=[f"hardware_enabled:{enabled}"],
                outputdir=str(output_root),
                log="NONE",
                report="NONE",
                stdout=StringIO(),
                stderr=StringIO(),
                console="quiet",
            )
        return exit_code, rig, rig_type, validate_settings

    def test_parent_and_standalone_suites_prepare_and_close_once(self):
        """子套件不能提前关闭父资源，单文件又必须自行准备并收尾。"""
        for standalone in (False, True):
            with self.subTest(standalone=standalone):
                source = (
                    self.source / "first.robot" if standalone else self.source
                )
                exit_code, rig, rig_type, _ = self.run_robot(source, True)
                self.assertEqual(exit_code, 0)
                rig_type.assert_called_once()
                rig.open.assert_called_once()
                rig.baseline.assert_called_once()
                rig.close.assert_called_once()
                self.assertEqual(
                    rig.run_scenario.call_args_list,
                    [call("TC-12", "unicast:client")]
                    + (
                        [] if standalone else [call("TC-12", "unicast:server")]
                    ),
                )
                self.assertEqual(
                    rig.restore.call_count, 2 if standalone else 3
                )
                results = json.loads(
                    (
                        self.root
                        / "output/specialties/sntp"
                        / "caseResults.json"
                    ).read_text(encoding="utf-8")
                )
                self.assertEqual(results[0]["test_id"], "sntp.fixture.first")
                self.assertEqual(results[0]["name"], "中文标题")
                cleanup = json.loads(
                    (
                        self.root
                        / "output/specialties/sntp"
                        / "cleanupSummary.json"
                    ).read_text(encoding="utf-8")
                )
                self.assertEqual(cleanup, dict(status="passed", errors=[]))

    def test_disabled_parent_and_standalone_suites_never_prepare_hardware(
        self,
    ):
        """默认跳过必须同时覆盖目录和单文件入口，不能误报未准备。"""
        for source in (self.source, self.source / "first.robot"):
            with self.subTest(source=source):
                exit_code, _, rig_type, validate_settings = self.run_robot(
                    source, False
                )
                self.assertEqual(exit_code, 0)
                rig_type.assert_not_called()
                validate_settings.assert_not_called()
                from robot.api import ExecutionResult

                result = ExecutionResult(str(self.root / "output/output.xml"))
                self.assertEqual(
                    result.statistics.total.skipped,
                    2 if source.is_dir() else 1,
                )

    def test_bad_parameter_is_rejected_before_hardware_preparation(self):
        """检查拼错开关、参数名和组合，阻止先建基线再发现用例定义错误。"""
        for switches in (
            "client=onn    server=off",
            "clinet=on    server=off",
            "client=on",
            "client=on    client=off    server=off",
        ):
            with self.subTest(switches=switches):
                self.write_group("first", switches)
                exit_code, _, rig_type, validate_settings = self.run_robot(
                    self.source, True
                )
                self.assertNotEqual(exit_code, 0)
                rig_type.assert_not_called()
                validate_settings.assert_not_called()

    def test_cleanup_failure_stops_next_group_and_closes_parent_resource(self):
        """恢复失败仍须由资源所属套件释放外设，第二组不能继续执行。"""
        exit_code, rig, _, _ = self.run_robot(
            self.source, True, [[], ["模拟恢复失败"]]
        )
        self.assertNotEqual(exit_code, 0)
        rig.run_scenario.assert_called_once_with("TC-12", "unicast:client")
        rig.close.assert_called_once()
        results = json.loads(
            (self.root / "output/specialties/sntp/caseResults.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(results[0]["outcome"], "cleanupFailure")

    def test_internal_error_stops_next_group_after_restoring_current_case(
        self,
    ):
        """真实 Robot 执行不得在脚本内部异常后继续下一组硬件场景。"""
        exit_code, rig, _, _ = self.run_robot(
            self.source,
            True,
            scenario_error=TypeError("内部类型错误"),
        )
        self.assertNotEqual(exit_code, 0)
        rig.run_scenario.assert_called_once()
        self.assertEqual(rig.restore.call_count, 2)
        rig.close.assert_called_once()
        results = json.loads(
            (self.root / "output/specialties/sntp/caseResults.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["test_outcome"], "testerFailure")
        self.assertEqual(results[0]["error_type"], "TypeError")
        self.assertIn("内部类型错误", results[0]["traceback"])


if __name__ == "__main__":
    unittest.main()
