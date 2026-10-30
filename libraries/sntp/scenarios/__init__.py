"""场景执行上下文；各业务模块通过同一上下文操作设备与时间源。"""

from libraries.sntp.checks import require
from libraries.sntp.product import client_initialization_commands
from libraries.sntp.rig import HardwareRig
from libraries.sntp.scenarios import time_boundaries
from libraries.sntp.scenarios.dispatch import run_scenario


class ScenarioRig(HardwareRig):
    """维护共用观察方法，并将稳定用例编号委派给对应业务模块。"""

    def run_scenario(self, case_id, variant="default"):
        return run_scenario(self, case_id, variant)

    def samples(self, count=1, cursor=None, timeout_seconds=5):
        self.log_stage(
            "观察",
            f"确认本轮至少 {count} 份时间报文已实际发送；"
            "校时结果另查状态和时钟。",
        )
        cursor = self.source.cursor() if cursor is None else cursor
        before_rx = self.counters()["SntpPktClientResponseRx"]
        self.wait(
            lambda remaining: (
                len(self.source.events_since(cursor, "reply"))
                + len(self.source.events_since(cursor, "broadcast"))
                >= count
            ),
            timeout_seconds,
            f"本轮 {count} 个发送样本",
        )
        self.recorder(
            dict(
                kind="sampleExposure",
                expected_count=count,
                cursor=cursor,
                receive_delta=(
                    self.counters()["SntpPktClientResponseRx"] - before_rx
                ),
            )
        )

    def resume(self, mode, options=None, **extra_settings):
        self.log_stage(
            "时间源",
            f"测试电脑开始{'单播应答' if mode == 'unicast' else '广播发送'}，"
            + ("使用本场景指定的测试报文。" if options else "使用正常报文。"),
        )
        return self.source.configure(
            options,
            reply_enabled=mode == "unicast",
            broadcast_enabled=mode == "broadcast",
            **extra_settings,
        )

    def accepted_offset(self, expected_seconds):
        self.log_stage(
            "观察",
            "读取本轮校时偏差字段offset，"
            f"预期约 {expected_seconds * 1000:g} 毫秒。",
        )

        def check(remaining_seconds):
            status_data = self.status(min(remaining_seconds, 2))
            if (
                abs(status_data["offset_ms"] - expected_seconds * 1000) < 150
                and status_data.get("operation_status")
                == "local system clock synchronized"
                and status_data["alarms"] == ("N", "N", "N")
            ):
                self.recorder(
                    dict(
                        kind="accepted_offset",
                        expected_seconds=expected_seconds,
                        observed_ms=status_data["offset_ms"],
                    )
                )
                return status_data
            return None

        return self.wait(check, 2, "捕获本轮成功校时的偏差字段（offset）", 0.1)

    def initial_client(self, mode="unicast"):
        self.log_stage(
            "准备",
            f"将{'单播' if mode == 'unicast' else '广播'}校时功能重新启用，"
            "等待首次同步。",
        )
        self.configure(
            client_initialization_commands(mode, self.settings["source_ip"])
        )

    def check_real_time_unchanged(self):
        clock_data = self.clock()
        require(
            clock_data["query_start_utc"] - 2
            <= clock_data["utc_seconds"]
            <= clock_data["query_end_utc"] + 2,
            "设备时间跟随了本应拒绝的错误时间。",
        )

    def rollover_synchronization(
        self, mode, boundary_name, phase, boundary_utc
    ):
        return time_boundaries.rollover_synchronization(
            self, mode, boundary_name, phase, boundary_utc
        )

    def date_rollover(self, mode, boundary_name, boundary_utc):
        return time_boundaries.date_rollover(
            self, mode, boundary_name, boundary_utc
        )
