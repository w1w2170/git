"""参数拼写错误不能执行其他场景；补充稳定性单场景检查之外的入口保护。"""

import unittest
from pathlib import Path
from unittest.mock import Mock

from robot.running import TestSuiteBuilder

from libraries.errors import ScenarioParameterError
from libraries.sntp.datasets import validate_suite
from libraries.sntp.scenarios import ScenarioRig


class ScenarioParameterTests(unittest.TestCase):
    def test_robot_datasets_are_accepted_by_parameter_validation(self):
        suite = TestSuiteBuilder().build(
            str(Path(__file__).resolve().parents[1] / "tests/sntp")
        )

        validate_suite(suite)

    def test_unknown_or_malformed_parameters_never_touch_hardware(self):
        invalid_datasets = (
            ("TC-01", "configuraton"),
            ("TC-02", "nan"),
            ("TC-03", "unknown"),
            ("TC-04", "retryRset"),
            ("TC-05", "wrongIP"),
            ("TC-06", "invalid:typo"),
            ("TC-07", "unicast:unknown:1:on"),
            ("TC-07", "unicast:length:47:off"),
            ("TC-08", "wrongPort:continous"),
            ("TC-09", "unicast:0:tracking"),
            ("TC-10", "unicast:inf"),
            ("TC-11", "lateDuplcate"),
            ("TC-12", "unicast:unknown"),
            ("TC-12", "unicast:clinet"),
            ("TC-13", "server:unknown:0"),
            ("TC-13", "server:valid:3"),
            ("TC-13", "server:timeout:default"),
            ("TC-14", "soruce"),
            ("TC-15", "unknown"),
            ("TC-16", "multicast:era2036"),
            ("TC-99", "default"),
        )
        for case_id, variant in invalid_datasets:
            with self.subTest(case=case_id, variant=variant):
                rig = Mock(spec=ScenarioRig)
                with self.assertRaises(ScenarioParameterError):
                    ScenarioRig.run_scenario(rig, case_id, variant)
                self.assertEqual(rig.mock_calls, [])
