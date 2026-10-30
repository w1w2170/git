"""设备状态、配置快照与数据集结果的字段约定，保持现有 JSON 结构。"""

from typing import Literal, NotRequired, TypedDict

Outcome = Literal[
    "passed",
    "functionalFailure",
    "environmentFailure",
    "testerFailure",
    "notCovered",
    "cancelled",
    "cleanupFailure",
]


class ConfigurationSnapshot(TypedDict):
    client_enabled: bool
    server_enabled: bool
    mode: Literal["unicast", "broadcast"]
    interval_seconds: int | None
    server_ip: str
    client_tssm: bool
    server_tssm: bool
    stratum_check: bool
    server_debug_port: NotRequired[bool]


class SntpStatus(ConfigurationSnapshot, total=False):
    state: str
    time_source: str
    operation_status: str
    reason: str | None
    alarms: tuple[str, str, str]
    offset_ms: float
    delta_ms: float | None
    receive_timeout_seconds: int


class CaseResult(TypedDict):
    case_id: str
    dataset: str
    test_id: str
    name: str
    outcome: Outcome
    cleanup_errors: list[str]
    started_utc: float
    test_outcome: NotRequired[Outcome]
    reason: NotRequired[str]
    duration_seconds: NotRequired[float]
    ended_utc: NotRequired[float]
    error_type: NotRequired[str]
    traceback: NotRequired[str]
