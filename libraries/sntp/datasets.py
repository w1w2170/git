"""将 Robot 业务关键字的具名参数转换为经过校验的内部场景参数。"""

from inspect import signature

from libraries.errors import ScenarioParameterError
from libraries.execution.identity import dataset_id
from libraries.sntp.scenarios.variants import validate_variant


def _dataset(case_id, variant):
    validate_variant(case_id, variant)
    return case_id, variant


def configuration(action, command=None):
    """查询确认设置与默认值生效，或检查非法命令被拒绝且原配置不变。"""
    if action == "configuration" and command is None:
        return _dataset("TC-01", action)
    if action == "invalid" and command:
        return _dataset("TC-01", f"invalid:{command}")
    raise ValueError("action 只能为 configuration 或携带 command 的 invalid")


def unicast(offset):
    """验证单播首次校时；offset 为相对主机 UTC 的偏移秒数。"""
    return _dataset("TC-02", str(offset))


def request_interval():
    """验证请求周期按一秒、五秒、一秒切换的稳定发包间隔。"""
    return _dataset("TC-03", "default")


def unicast_timeout(path):
    """停止单播应答，检查超时、成功应答打断连续失败或首次同步前状态。"""
    return _dataset("TC-04", path)


def broadcast(source):
    """验证正常广播、错误源地址或错误源端口的处理。"""
    return _dataset("TC-05", source)


def poll_timeout(poll=None, invalid=None):
    """检查广播Poll字段对应的超时值；Poll为0或1时还检查实际超时。"""
    if (poll is None) == (invalid is None):
        raise ValueError("poll 与 invalid 必须且只能指定一项")
    variant = str(poll) if invalid is None else f"invalid:{invalid}"
    return _dataset("TC-06", variant)


def packet_compatibility(mode, field, value, check):
    """验证报文指定字段与校验开关；check 为 on 或 off。"""
    return _dataset("TC-07", f"{mode}:{field}:{value}:{check}")


def receive_deadline(source, flow):
    """验证无关流量后的正常应答或持续无关流量下的接收期限。"""
    source = "5" if source == "mode5" else source
    return _dataset("TC-08", f"{source}:{flow}")


def strict_recovery(mode, direction, path):
    """检查1秒恢复门限；direction指定时间源前移positive或后移negative。"""
    signs = {"negative": "-1", "positive": "1"}
    if direction not in signs:
        raise ValueError("direction 只能为 negative 或 positive")
    return _dataset("TC-09", f"{mode}:{signs[direction]}:{path}")


def holdover(mode, offset=None, path=None):
    """检查断源后的1小时恢复限制；offset是相对主机UTC的秒数。"""
    if (offset is None) == (path is None):
        raise ValueError("offset 与 path 必须且只能指定一项")
    if path is not None and path != "reasonTransition":
        raise ValueError("path 只能为 reasonTransition")
    return _dataset("TC-10", f"{mode}:{offset if path is None else path}")


def association(path):
    """检查应答回填请求时间的兼容预期，或迟到重复应答后的新校时。"""
    return _dataset("TC-11", path)


def switches(mode, client, server):
    """用client和server两个独立开关检查同一交换机的校时与对外应答。"""
    combinations = {
        ("off", "off"): "off",
        ("on", "off"): "client",
        ("off", "on"): "server",
        ("on", "on"): "both",
    }
    if (client, server) not in combinations:
        raise ValueError("client 和 server 只能为 on 或 off")
    return _dataset("TC-12", f"{mode}:{combinations[client, server]}")


def device_server(
    state, kind, mode=None, version=None, length=None, check=None
):
    """验证设备服务端；根据 kind 明确提供请求模式、版本、长度或开关。"""
    fields = dict(mode=mode, version=version, length=length, check=check)
    required = {
        "valid": ("mode", "version"),
        "mode": ("mode",),
        "version": ("version",),
        "short": ("length",),
        "tssm": ("check",),
        "timeout": (),
    }
    if kind not in required or {
        name for name, value in fields.items() if value is not None
    } != set(required[kind]):
        raise ValueError(f"kind={kind!r} 的请求字段缺失或包含无关参数")
    value = ",".join(str(fields[name]) for name in required[kind]) or "default"
    return _dataset("TC-13", f"{state}:{kind}:{value}")


def transitions(target):
    """验证模式或真实双源切换后继续同步并切回原配置。"""
    return _dataset("TC-14", target)


def lifecycle(combination):
    """反复启停交换机校时、对外应答或两项组合，逐轮及最终检查业务。"""
    if combination in ("broadcastBurst", "broadcastBurstNegative"):
        raise ValueError("密集广播使用独立的密集广播校时关键字")
    return _dataset("TC-15", combination)


def broadcast_burst(direction="positive"):
    """不足1秒内发送40份快或慢两小时的广播，检查走时及后续小幅校时。"""
    variants = {
        "positive": "broadcastBurst",
        "negative": "broadcastBurstNegative",
    }
    if direction not in variants:
        raise ValueError("direction 只能为 positive 或 negative")
    return _dataset("TC-15", variants[direction])


def time_boundary(mode, boundary):
    """检查特殊日期或闰秒通知；UTC参考日期换算为北京时间写入设备。"""
    return _dataset("TC-16", f"{mode}:{boundary}")


DATASET_KEYWORDS = {
    "验证 SNTP 配置设置与非法参数保护": configuration,
    "验证 SNTP 单播首次校时": unicast,
    "验证 SNTP 请求周期调整": request_interval,
    "验证 SNTP 单播无应答检测与恢复": unicast_timeout,
    "验证 SNTP 广播来源过滤": broadcast,
    "验证 SNTP 广播超时设置与断源检测": poll_timeout,
    "验证 SNTP 校时报文字段与校验开关": packet_compatibility,
    "验证 SNTP 单播应答等待与无关报文": receive_deadline,
    "验证 SNTP 时间跳变与1秒恢复门限": strict_recovery,
    "验证 SNTP 断源后的1小时恢复门限": holdover,
    "验证 SNTP 请求应答匹配与迟到重复应答": association,
    "验证 SNTP 交换机校时与对外应答开关": switches,
    "验证 SNTP 交换机对外应答": device_server,
    "验证 SNTP 模式与时间源切换": transitions,
    "验证 SNTP 循环启停": lifecycle,
    "验证 SNTP 密集广播后的校时": broadcast_burst,
    "验证 SNTP 特殊日期与闰秒通知": time_boundary,
}


def resolve_dataset(keyword_name, arguments=(), named_arguments=None):
    """校验关键字名称、参数名、必填项、取值和组合，不访问设备。"""
    try:
        builder = DATASET_KEYWORDS[keyword_name]
        return builder(*arguments, **(named_arguments or {}))
    except (KeyError, TypeError, ValueError) as error:
        raise ScenarioParameterError(
            f"{keyword_name} 数据集参数无效：{error}"
        ) from error


def keyword_arguments(keyword_name):
    return [
        name if parameter.default is parameter.empty else f"{name}=None"
        for name, parameter in signature(
            DATASET_KEYWORDS[keyword_name]
        ).parameters.items()
    ]


def scenario_for_test(test):
    """读取 Robot 的字面具名参数，提前发现拼写错误和意外增加的步骤。"""
    if len(test.body) != 1:
        raise ScenarioParameterError(f"{test.name} 必须只有一个业务场景入口")
    invocation = test.body[0]
    named_arguments = {}
    for argument in invocation.args:
        name, separator, value = argument.partition("=")
        if not separator or name in named_arguments:
            raise ScenarioParameterError(
                f"{test.name} 必须使用不重复的具名参数：{argument!r}"
            )
        named_arguments[name] = value
    return resolve_dataset(invocation.name, named_arguments=named_arguments)


def validate_suite(suite):
    """在硬件准备前校验源文件定义，并拒绝重复稳定标识。"""
    identifiers = set()

    def validate(current_suite):
        for test in current_suite.tests:
            identifier = dataset_id(test)
            if identifier in identifiers:
                raise ScenarioParameterError(
                    f"数据集稳定标识重复：{identifier}"
                )
            identifiers.add(identifier)
            scenario_for_test(test)
        for child_suite in current_suite.suites:
            validate(child_suite)

    validate(suite)
