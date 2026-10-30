"""验证产品状态、时钟、计数解析及原配置恢复命令。"""

import unittest
from datetime import datetime, timezone
from pathlib import Path

from libraries.sntp.product import (
    device_clock_command,
    parse_clock,
    parse_counters,
    parse_sntp_status,
    restore_commands,
    snapshot_configuration,
)


class ProductParserTests(unittest.TestCase):
    def setUp(self):
        self.disabled_output = (
            Path(__file__).parent / "fixtures/productSntpDisabled.txt"
        ).read_text(encoding="utf-8")
        self.runtime_fields = (
            "\n"
            "Time Source: sntp\n"
            "Sntp state: sync\n"
            "Freerun reason: source error\n"
            "g_sntpOpeStatus: local system clock synchronized\n"
        )

    def test_disabled_client_has_no_invented_runtime_fields(self):
        status_data = parse_sntp_status(self.disabled_output)
        self.assertFalse(status_data["client_enabled"])
        self.assertNotIn("state", status_data)
        self.assertNotIn("syncCount", status_data)

    def test_synchronized_state_allows_historical_reason(self):
        enabled_output = (
            self.disabled_output.replace(
                "[SNTP Client] disable", "[SNTP Client] enable"
            )
            + self.runtime_fields
        )
        status_data = parse_sntp_status(enabled_output.replace("\n", "\r\n"))
        self.assertEqual(status_data["state"], "sync")
        self.assertEqual(status_data["reason"], "source error")

    def test_enabled_client_missing_runtime_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_sntp_status(
                self.disabled_output.replace(
                    "[SNTP Client] disable", "[SNTP Client] enable"
                )
            )

    def test_broadcast_rtt_and_timeout(self):
        broadcast_output = (
            Path(__file__).parent / "fixtures/productSntpBroadcastDisabled.txt"
        ).read_text(encoding="utf-8")
        status_data = parse_sntp_status(broadcast_output)
        self.assertIsNone(status_data["interval_seconds"])
        self.assertIsNone(status_data["delta_ms"])
        self.assertEqual(status_data["receive_timeout_seconds"], 96)

    def test_clock_reads_utc_and_china_local_time(self):
        clock_data = parse_clock(
            (
                "Local time: 2026-10-26 16:00:00\n"
                "Universal time: 2026-10-26 08:00:00\n"
            )
        )
        self.assertEqual(
            clock_data["local_seconds"] - clock_data["utc_seconds"], 28800
        )

    def test_date_boundary_commands_use_china_local_date(self):
        targets = [
            ((2030, 6, 30, 23, 59, 57), "clock datetime 2030 7 1 7 59 57"),
            ((2030, 12, 31, 23, 59, 56), "clock datetime 2031 1 1 7 59 56"),
            ((2036, 2, 7, 6, 28, 14), "clock datetime 2036 2 7 14 28 14"),
            ((2038, 1, 19, 3, 14, 5), "clock datetime 2038 1 19 11 14 5"),
        ]
        for date_parts, expected_command in targets:
            with self.subTest(date_parts=date_parts):
                target_utc = datetime(
                    *date_parts, tzinfo=timezone.utc
                ).timestamp()
                self.assertEqual(
                    device_clock_command(target_utc), expected_command
                )

    def test_protocol_counts_remain_independent(self):
        counts = parse_counters(
            (
                "SntpPktClientRequestTx: 20\n"
                "SntpPktClientResponseRx: 19\n"
                "SntpPktClientResRxT3Err: 18\n"
                "SntpPktServerRequestRx: 8\n"
                "SntpPktServerResponseTx: 0\n"
            )
        )
        self.assertEqual(counts["SntpPktClientResponseRx"], 19)
        self.assertEqual(counts["SntpPktServerResponseTx"], 0)

    def test_restore_uses_original_values_instead_of_defaults(self):
        snapshot_data = snapshot_configuration(
            parse_sntp_status(self.disabled_output)
        )
        commands = restore_commands(snapshot_data)
        self.assertIn("sntp client request-interval 60", commands)
        self.assertIn("sntp client tssm disable", commands)
        self.assertEqual(commands[-1], "no sntp client enable")
        self.assertNotIn("sntp client disable", commands)
