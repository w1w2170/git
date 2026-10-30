"""将内部状态和结果转换为报告使用的中文，保留原始协议数据。"""

FIELD_LABELS = {
    "client_enabled": "交换机校时功能",
    "server_enabled": "交换机对外应答功能",
    "server_debug_port": "设备服务端选择调试网段",
    "mode": "校时运行模式",
    "interval_seconds": "单播请求周期（秒）",
    "receive_timeout_seconds": "广播接收超时（秒）",
    "server_ip": "时间源地址",
    "client_tssm": "校时报文产品标识校验",
    "server_tssm": "对外应答的产品标识校验",
    "stratum_check": "层级校验",
    "state": "同步状态",
    "reason": "守时原因",
    "time_source": "时钟来源",
    "operation_status": "操作状态",
    "alarms": "告警（HostTPortAlm/HostTSrvAlm/HostContAlm）",
    "offset_ms": "校时偏差（毫秒）",
    "delta_ms": "往返时延（毫秒）",
}
VALUE_LABELS = {
    "mode": {"unicast": "单播", "broadcast": "广播"},
    "state": {
        "init": "初始状态（尚未首次同步）",
        "sync": "已同步",
        "freerun": "守时（依靠本地时钟走时）",
    },
    "reason": {
        "source error": "时间源异常",
        "timeout": "超时",
        "time skew": "时间跳变",
    },
    "time_source": {"sntp": "SNTP时间源", "local": "本地时钟"},
    "operation_status": {
        "local system clock synchronized": "本地系统时钟已同步",
        "server 1 not synchronized": "时间源1未同步",
        "server 1 not responding": "时间源1无应答",
    },
}
OUTCOME_LABELS = {
    "passed": "通过",
    "notCovered": "未覆盖",
    "cancelled": "手动停止",
    "environmentFailure": "环境失败",
    "functionalFailure": "功能失败",
    "testerFailure": "测试器内部错误",
    "cleanupFailure": "清理失败",
}


def describe_value(field_name, value):
    if value is None:
        return "不可见或缺失"
    if isinstance(value, bool):
        return "开启" if value else "关闭"
    if field_name == "alarms":
        return "/".join(value)
    return str(VALUE_LABELS.get(field_name, {}).get(value, value))


def describe_status(status_data):
    return "；".join(
        f"{FIELD_LABELS.get(field_name, field_name)}="
        f"{describe_value(field_name, value)}"
        for field_name, value in status_data.items()
    )
