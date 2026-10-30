"""SNTP 配置与参考时间恢复、外设和主机服务释放。"""

from libraries.sntp.checks import require
from libraries.sntp.product import (
    client_configuration_commands,
    restore_commands,
)


class RecoveryManager:
    def __init__(self, rig):
        self.rig = rig

    def restore(self):
        rig = self.rig
        rig.log_stage(
            "测试收尾",
            "停止异常流量，校准受影响的设备时间，再恢复快照中的原配置并查询确认。",
        )
        rig.restoring = True
        try:
            errors = rig._restore()
            rig.log_stage(
                "恢复",
                "恢复失败：" + "；".join(errors)
                if errors
                else "本项测试收尾检查完成。",
            )
            return errors
        finally:
            rig.restoring = False
            rig.server_access = None

    def _restore(self):
        rig = self.rig
        errors = []
        for source in rig.auxiliary_sources:
            try:
                source.stop()
            except BaseException as error:
                errors.append(str(error))
        rig.auxiliary_sources.clear()
        if (
            not rig.console
            or not rig.original_configuration
            or not rig.configuration_touched
        ):
            return errors
        try:
            if rig.source:
                rig.source.clock.set_offset(0)
                rig.source.configure()
            if rig.clock_touched and rig.source:
                rig.configure(
                    [
                        "no sntp client enable",
                        *client_configuration_commands(
                            "unicast", rig.settings["source_ip"]
                        ),
                        "sntp client enable",
                    ]
                )
                rig.wait_state(dict(state="sync", time_source="sntp"), 8)
                rig.wait_new_unicast_request()
                rig.assert_clock_near_source()
                rig.clock_touched = False
        except BaseException as error:
            errors.append(f"恢复参考时间失败：{error}")
        for command_text in restore_commands(rig.original_configuration):
            try:
                rig.console.configuration_view()
                rig.console.execute(command_text)
            except BaseException as error:
                errors.append(f"恢复命令 {command_text} 失败：{error}")
        restored_configuration = None
        try:
            restored_configuration = (
                rig.read_configuration_with_temporary_mode()
            )
            require(
                restored_configuration == rig.original_configuration,
                "原 SNTP 配置恢复回读不符。",
            )
            rig.console.execution_view()
            rig.configuration_touched = False
        except BaseException as error:
            errors.append(str(error))
        rig.recorder(
            dict(
                kind="cleanup",
                errors=errors,
                restored_configuration=restored_configuration,
            )
        )
        return errors

    def close(self):
        rig = self.rig
        errors = []
        try:
            errors.extend(rig.restore())
        except BaseException as error:
            # 恢复包含证据写盘；写盘或诊断失败仍须继续释放所有资源。
            errors.append(f"恢复流程异常：{error}")
        for source in rig.auxiliary_sources:
            try:
                source.stop()
            except BaseException as error:
                errors.append(f"附加测试源释放失败：{error}")
        rig.auxiliary_sources.clear()
        if rig.source:
            try:
                rig.source.stop()
            except BaseException as error:
                errors.append(str(error))
            rig.source = None
        if rig.console:
            try:
                rig.console.close()
            except BaseException as error:
                errors.append(str(error))
            rig.console = None
        try:
            rig.service_guard.restore()
        except BaseException as error:
            errors.append(str(error))
        return errors
