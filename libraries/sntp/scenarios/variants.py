"""校验场景参数；在配置设备或启用流量之前拒绝未知分支。"""

import math

from libraries.errors import ScenarioParameterError

MODES = ("unicast", "broadcast")
SIMPLE_VARIANTS = {
    "TC-03": ("default",),
    "TC-04": ("timeout", "retryReset", "init"),
    "TC-05": ("normal", "wrongPort", "wrongIp"),
    "TC-11": ("zero", "mismatch", "lateDuplicate"),
    "TC-14": ("mode", "source"),
    "TC-15": (
        "unicast",
        "broadcast",
        "server",
        "shared",
        "broadcastBurst",
        "broadcastBurstNegative",
    ),
}
BOUNDARIES = (
    "era2036",
    "unix2038",
    "era2036Fraction",
    "overflow2038",
    "positiveLeap",
    "negativeLeap",
    "outsidePlus",
    "outsideMinus",
    "clearInvalid",
    "clearDisabled",
)


def _choice(value, choices):
    if value not in choices:
        raise ValueError(f"未知取值 {value!r}，允许值为 {', '.join(choices)}")


def _parts(variant, count):
    parts = variant.split(":")
    if len(parts) != count or any(not part for part in parts):
        raise ValueError(f"需要 {count} 个非空字段，以冒号分隔")
    return parts


def _integer(value, minimum, maximum):
    number = int(value)
    if not minimum <= number <= maximum:
        raise ValueError(f"整数必须在 {minimum}～{maximum} 范围内")
    return number


def _offset(value):
    if not math.isfinite(float(value)):
        raise ValueError("时间偏移必须是有限数")


def _invalid_packet(variant):
    mode, field_name, value_text, check = _parts(variant, 4)
    _choice(mode, MODES)
    _choice(check, ("on", "off"))
    limits = {
        "length": (0, 65507),
        "version": (0, 7),
        "mode": (0, 7),
        "zero_transmit": (1, 1),
        "tssm": (0, 0),
        "li": (3, 3),
        "stratum": (0, 255),
    }
    _choice(field_name, limits)
    value = _integer(value_text, *limits[field_name])
    if check == "off":
        _choice(field_name, ("tssm", "li", "stratum"))
    if field_name == "mode" and (mode != "broadcast" or value == 5):
        raise ValueError("模式字段场景仅支持广播客户端接收非模式5报文")


def _device_server(variant):
    state, kind, value = _parts(variant, 3)
    _choice(state, ("server", "both", "init"))
    _choice(kind, ("valid", "mode", "version", "short", "tssm", "timeout"))
    if state == "init":
        _choice(kind, ("valid",))
    if kind == "valid":
        values = value.split(",")
        if len(values) != 2:
            raise ValueError("合法请求需要模式、版本两个整数，以逗号分隔")
        _choice(values[0], ("1", "3"))
        _integer(values[1], 1, 4)
    elif kind == "mode":
        if _integer(value, 0, 7) in (1, 3):
            raise ValueError("非法请求模式不能为1或3")
    elif kind == "version":
        if 1 <= _integer(value, 0, 7) <= 4:
            raise ValueError("非法请求版本不能为1～4")
    elif kind == "short":
        _integer(value, 1, 47)
    elif kind == "tssm":
        _choice(value, ("on", "off"))
    else:
        _choice(state, ("both",))
        _choice(value, ("default",))


def _validate(case_id, variant):
    if case_id in SIMPLE_VARIANTS:
        _choice(variant, SIMPLE_VARIANTS[case_id])
    elif case_id == "TC-01":
        if variant != "configuration":
            prefix, command = _parts(variant, 2)
            _choice(prefix, ("invalid",))
            if not command.startswith("sntp "):
                raise ValueError("非法命令场景需要一条 SNTP 命令")
    elif case_id in ("TC-02", "TC-06"):
        if case_id == "TC-02":
            _offset(variant)
        elif variant not in ("invalid:version", "invalid:zero"):
            _integer(variant, -128, 127)
    elif case_id == "TC-07":
        _invalid_packet(variant)
    elif case_id == "TC-08":
        source, flow = _parts(variant, 2)
        if source not in ("wrongPort", "wrongIp"):
            if _integer(source, 0, 7) == 4:
                raise ValueError("无关流量不能使用合法应答模式4")
        _choice(flow, ("thenValid", "continuous"))
    elif case_id == "TC-09":
        mode, sign, path = _parts(variant, 3)
        _choice(mode, MODES)
        _choice(sign, ("-1", "1"))
        _choice(path, ("tracking", "sourceError"))
    elif case_id in ("TC-10", "TC-12", "TC-16"):
        mode, value = _parts(variant, 2)
        _choice(mode, MODES)
        if case_id == "TC-10":
            if value != "reasonTransition":
                _offset(value)
        elif case_id == "TC-12":
            _choice(value, ("off", "client", "server", "both"))
        else:
            _choice(value, BOUNDARIES)
    elif case_id == "TC-13":
        _device_server(variant)
    else:
        raise ValueError("未知用例编号")


def validate_variant(case_id, variant):
    """只校验实现支持的参数语法和组合，不读取设备型号或执行硬件操作。"""
    try:
        if not isinstance(variant, str) or not variant:
            raise ValueError("数据集参数必须为非空字符串")
        if "\r" in variant or "\n" in variant:
            raise ValueError("数据集参数不能包含换行")
        _validate(case_id, variant)
    except (ValueError, TypeError) as error:
        raise ScenarioParameterError(
            f"{case_id} 数据集参数无效：{variant!r}；{error}"
        ) from error
