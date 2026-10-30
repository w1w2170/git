"""时间跳变或源异常后的1秒限制，以及断源后的1小时校时恢复。"""

from libraries.sntp.checks import require
from libraries.sntp.scenarios.variants import validate_variant
from protocols.sntp.server import PacketOptions


def run_strict_recovery(rig, variant):
    validate_variant("TC-09", variant)
    mode, sign_text, path = variant.split(":")
    sign = int(sign_text)
    tracking_offset = rig.expectations["strict_recovery_threshold_seconds"] / 2
    jump_offset = rig.expectations["strict_recovery_threshold_seconds"] * 2
    rig.baseline(mode)
    rig.clock_touched = True
    if path == "sourceError":
        rig.log_stage(
            "触发", "发送版本字段为5的异常报文，确认设备报告时间源异常。"
        )
        rig.resume(mode, PacketOptions(version=5))
        rig.wait_state(dict(state="freerun", reason="source error"), 2)
    else:
        rig.log_stage(
            "触发",
            f"时间源移动 {sign * tracking_offset:g} 秒"
            "（正值前移、负值后移），检查设备能否校正小偏差。",
        )
        rig.source.clock.shift(sign * tracking_offset)
        rig.accepted_offset(sign * tracking_offset)
        rig.samples(2)
        rig.wait_state(dict(state="sync", alarms=("N", "N", "N")), 8)
        rig.assert_clock_near_source()
    rig.log_stage(
        "触发",
        f"时间源再移动 {sign * jump_offset:g} 秒，"
        "检查超过1秒恢复门限的时间不被采纳。",
    )
    rig.source.clock.shift(sign * jump_offset)
    rig.resume(mode)
    expected = dict(
        state="freerun",
        reason="source error" if path == "sourceError" else "time skew",
        operation_status="server 1 not synchronized",
    )
    if path != "sourceError":
        expected["alarms"] = ("N", "Y", "Y")
    rig.wait_state(expected, 2)
    observations = rig.observe(5, rig.status, 0.5)
    require(
        all(
            all(
                status_data.get(key_name) == value
                for key_name, value in expected.items()
            )
            for status_data in observations
        ),
        "持续超阈值样本改变了守时原因或告警。",
    )
    if path == "sourceError":
        rig.log_stage(
            "触发",
            "时间源异常后继续停止报文，再恢复同样偏差；仍应按1秒门限处理。",
        )
        rig.source.configure(reply_enabled=False)
        rig.observe(16 if mode == "unicast" else 5)
        require(
            rig.status()["reason"] == "source error",
            "时间源异常被超时替换，错误改用了断源后的1小时恢复规则。",
        )
        rig.resume(mode)
        rig.samples(2)
        require(
            rig.status()["state"] == "freerun"
            and rig.status()["reason"] == "source error",
            "源异常后即使继续超时，也不应改用1小时规则接受约2秒偏差。",
        )
    rig.log_stage(
        "触发", "将相对设备的时间偏差缩小到约0.5秒，检查重新同步和实际校时。"
    )
    rig.source.clock.shift(-sign * (jump_offset - tracking_offset))
    rig.resume(mode)
    rig.wait_state(
        dict(state="sync", time_source="sntp", alarms=("N", "N", "N")), 8
    )
    rig.samples(2)
    rig.assert_clock_near_source()


def run_holdover(rig, variant):
    validate_variant("TC-10", variant)
    mode, offset_text = variant.split(":")
    rig.baseline(mode)
    rig.clock_touched = True
    if offset_text == "reasonTransition":
        rig.log_stage(
            "触发", "将当前时间源前移2秒，先确认设备因时间跳变进入守时。"
        )
        rig.source.clock.shift(2)
        rig.wait_state(
            dict(state="freerun", reason="time skew", alarms=("N", "Y", "Y")),
            2,
        )
    rig.log_stage(
        "触发", "停止测试时间源报文，等待设备超时并依靠本地时钟走时。"
    )
    rig.source.configure(reply_enabled=False)
    rig.wait_state(
        dict(state="freerun", reason="timeout", alarms=("Y", "Y", "N")),
        16 if mode == "unicast" else 5,
    )
    offset_seconds = (
        2 if offset_text == "reasonTransition" else float(offset_text)
    )
    rig.log_stage(
        "触发",
        f"恢复相对主机UTC偏移 {offset_seconds:g} 秒的时间源，"
        "保持交换机校时功能运行，检查1小时恢复规则。",
    )
    rig.source.clock.set_offset(offset_seconds)
    rig.resume(mode)
    if (
        abs(offset_seconds)
        < rig.expectations["holdover_recovery_threshold_seconds"]
    ):
        rig.wait_state(
            dict(state="sync", time_source="sntp", alarms=("N", "N", "N")),
            8,
        )
        if mode == "unicast":
            rig.wait_new_unicast_request()
        rig.assert_clock_near_source()
    else:
        rig.samples(2)
        status_data = rig.status()
        require(
            status_data["state"] == "freerun"
            and status_data["reason"] == "timeout",
            "设备采纳了超出断源后1小时恢复门限的错误时间。",
        )
        rig.check_real_time_unchanged()
