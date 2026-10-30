"""验证设备身份仅记录、型号默认地址及固定串口参数。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from libraries.errors import EnvironmentSetupError, NotCoveredError
from libraries.sntp.expectations import get_sntp_expectations
from libraries.sntp.product import parse_device_version, parse_sntp_status
from libraries.sntp.rig import HardwareRig
from libraries.sntp.scenarios import ScenarioRig
from libraries.sntp.settings import validate_settings

SITE_SETTINGS = dict(
    serial_port="unused",
    source_ip="192.168.2.10",
    secondary_source_ip="192.168.2.11",
    device_ip="192.168.2.254",
    broadcast_address="192.168.2.255",
)
EXPECTED_DEFAULT_SERVERS = {
    "TY_PA5745A": "192.168.1.3",
    "TY_PA5745B": "192.168.1.3",
    "TY_PA5750A": "192.168.2.3",
    "TY_PA5750C": "192.168.2.3",
    "TY_PA5752A": "192.168.2.3",
    "TY_PA5752B": "192.168.2.3",
    "TY_PA5752C": "192.168.2.3",
}


class SwitchModelTests(unittest.TestCase):
    def test_any_model_and_firmware_are_recorded_without_matching(self):
        info = parse_device_version(
            (
                "Product type: TY_PA9999Z\r\n"
                "Product Version: V99.88\r\n"
                "Build time: future build\r\n"
            )
        )
        self.assertEqual(
            info,
            dict(
                model="TY_PA9999Z",
                product_version="V99.88",
                build_info="future build",
            ),
        )
        self.assertEqual(
            parse_device_version("unstructured version output"),
            dict(model=None, product_version=None, build_info=None),
        )

    def test_seven_model_rules_accept_case_and_prefix_variants(self):
        for model, expected_ip in EXPECTED_DEFAULT_SERVERS.items():
            for variant in (
                model,
                model.lower(),
                model.removeprefix("TY_PA"),
                model.replace("_", "-"),
            ):
                with self.subTest(model=variant):
                    expected = get_sntp_expectations(variant)
                    self.assertEqual(
                        expected["default_server_ip"], expected_ip
                    )
                    self.assertEqual(
                        expected["default_request_interval_seconds"], 60
                    )
                    self.assertEqual(
                        expected["strict_recovery_threshold_seconds"], 1
                    )
                    self.assertEqual(
                        expected["holdover_recovery_threshold_seconds"], 3600
                    )
        self.assertIsNone(
            get_sntp_expectations("other-model")["default_server_ip"]
        )

    def test_site_fields_cannot_override_fixed_settings(
        self,
    ):
        settings = validate_settings(
            dict(
                SITE_SETTINGS,
                baud_rate=9600,
                console_encoding="gbk",
                unused_setting="ignoredValue",
            )
        )
        self.assertEqual(settings["baud_rate"], 115200)
        self.assertEqual(settings["console_encoding"], "utf-8")
        self.assertNotIn("unused_setting", settings)
        self.assertEqual(validate_settings(SITE_SETTINGS), settings)

    @patch("libraries.sntp.rig.require_credentials")
    @patch("libraries.sntp.rig.SntpSource")
    @patch("libraries.sntp.rig.SwitchConsole")
    def test_version_precedes_sntp_for_known_and_unknown_models(
        self, console_type, source_type, require_credentials
    ):
        disabled_output = (
            Path(__file__).parent / "fixtures/productSntpDisabled.txt"
        ).read_text(encoding="utf-8")
        for model in ("TY_PA5745B", "TY_PA9999Z", None):
            with (
                self.subTest(model=model),
                tempfile.TemporaryDirectory() as directory_name,
            ):
                version_text = (
                    f"Product type: {model}\nProduct Version: V88.99\n"
                    if model
                    else "version text without labels"
                )
                outputs = {
                    "show version": version_text,
                    "show sntp": disabled_output,
                    "show clock": (
                        "Local time: 2026-10-27 16:00:00\n"
                        "Universal time: 2026-10-27 08:00:00\n"
                        "Timezone: UTC(8)\n"
                    ),
                }
                console = Mock()
                console.query.side_effect = lambda command, timeout=None: (
                    outputs[command]
                )
                console_type.return_value.open.return_value = console
                rig = HardwareRig(SITE_SETTINGS, directory_name)
                rig.service_guard = Mock()
                rig.check_bindings = Mock()
                try:
                    rig.open()
                    self.assertEqual(
                        [
                            entry.args[0]
                            for entry in console.query.call_args_list
                        ],
                        ["show version", "show sntp", "show clock"],
                    )
                    metadata = json.loads(
                        (Path(directory_name) / "runMetadata.json").read_text(
                            encoding="utf-8"
                        )
                    )
                    self.assertEqual(metadata["device"]["model"], model)
                    self.assertEqual(
                        (Path(directory_name) / "deviceVersion.txt").read_text(
                            encoding="utf-8"
                        ),
                        version_text,
                    )
                    self.assertEqual(
                        metadata["specialties"]["sntp"]["expectations"][
                            "default_server_ip"
                        ],
                        "192.168.1.3" if model == "TY_PA5745B" else None,
                    )
                    self.assertEqual(
                        metadata["specialties"]["sntp"]["settings"][
                            "baud_rate"
                        ],
                        115200,
                    )
                finally:
                    rig.close()

    @patch("libraries.sntp.rig.require_credentials")
    @patch("libraries.sntp.rig.SwitchConsole")
    def test_device_identity_survives_later_status_parsing_failure(
        self, console_type, require_credentials
    ):
        with tempfile.TemporaryDirectory() as directory_name:
            console = Mock()
            console.query.side_effect = [
                "Product type: TY_PA5752C\nProduct Version: V77\n",
                "invalid status",
            ]
            console_type.return_value.open.return_value = console
            rig = HardwareRig(SITE_SETTINGS, directory_name)
            rig.service_guard = Mock()
            rig.check_bindings = Mock()
            with self.assertRaises(EnvironmentSetupError):
                rig.open()
            metadata = json.loads(
                (Path(directory_name) / "runMetadata.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(metadata["device"]["model"], "TY_PA5752C")
            self.assertEqual(metadata["device"]["product_version"], "V77")
            rig.service_guard.restore.assert_called_once()

    def prepare_scenario(self, directory_name, model):
        rig = ScenarioRig(SITE_SETTINGS, directory_name)
        rig.expectations = get_sntp_expectations(model)
        rig.source = Mock()
        rig.source.events_since.return_value = []
        rig.configure = Mock()
        rig.counters = Mock(return_value=dict(SntpPktClientRequestTx=0))
        rig.observe = Mock()
        rig.baseline = Mock()
        disabled_output = (
            Path(__file__).parent / "fixtures/productSntpDisabled.txt"
        ).read_text(encoding="utf-8")
        rig.status = Mock(
            return_value=dict(parse_sntp_status(disabled_output), state="sync")
        )
        rig.console = Mock()
        rig.console.execute.return_value = "Syntax error: Illegal parameter"
        return rig

    def test_configuration_case_checks_each_models_actual_default_server(self):
        for model, expected_ip in EXPECTED_DEFAULT_SERVERS.items():
            with (
                self.subTest(model=model),
                tempfile.TemporaryDirectory() as directory_name,
            ):
                rig = self.prepare_scenario(directory_name, model)
                rig.run_scenario("TC-01", "configuration")
                self.assertIn(
                    call(
                        ["no sntp client server-ip"],
                        dict(server_ip=expected_ip),
                    ),
                    rig.configure.call_args_list,
                )
                self.assertIn(
                    call(
                        ["no sntp client request-interval"],
                        dict(interval_seconds=60),
                    ),
                    rig.configure.call_args_list,
                )

    def test_unknown_default_only_leaves_configuration_dataset_uncovered(self):
        with tempfile.TemporaryDirectory() as directory_name:
            rig = self.prepare_scenario(directory_name, "new-model")
            with self.assertRaises(NotCoveredError):
                rig.run_scenario("TC-01", "configuration")
            rig.run_scenario("TC-01", "invalid:sntp client request-interval 0")
            rig.console.execute.assert_called_once_with(
                "sntp client request-interval 0", expect_error=True
            )
