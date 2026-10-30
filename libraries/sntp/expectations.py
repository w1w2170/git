"""公司交换机共用的 SNTP 产品预期与默认地址规则。"""

import re

COMMON_EXPECTATIONS = {
    "default_mode": "unicast",
    "default_request_interval_seconds": 60,
    "maximum_request_interval_seconds": 3600,
    "broadcast_poll_minimum": 0,
    "broadcast_poll_maximum": 10,
    "broadcast_timeout_multiplier": 3,
    "invalid_poll_timeout_seconds": 96,
    "strict_recovery_threshold_seconds": 1,
    "holdover_recovery_threshold_seconds": 3600,
    "server_reply_version": 4,
    "server_reply_poll": 6,
    "server_reply_precision": -20,
}
DEFAULT_SERVER_IPS = {
    "5745A": "192.168.1.3",
    "5745B": "192.168.1.3",
    "5750A": "192.168.2.3",
    "5750C": "192.168.2.3",
    "5752A": "192.168.2.3",
    "5752B": "192.168.2.3",
    "5752C": "192.168.2.3",
}
ORIGINATE_COMPATIBLE_MODELS = frozenset(
    ("5750A", "5750C", "5752A", "5752B", "5752C")
)


def get_sntp_expectations(model, originate_compatible=None):
    """型号选择已知产品预期；显式配置可指定 Originate 策略。"""
    model_key = re.sub(r"[^A-Z0-9]", "", (model or "").upper())
    if model_key.startswith("TYPA"):
        model_key = model_key[4:]
    elif model_key.startswith("PA"):
        model_key = model_key[2:]
    compatibility = originate_compatible
    if compatibility is None and model_key in DEFAULT_SERVER_IPS:
        compatibility = model_key in ORIGINATE_COMPATIBLE_MODELS
    return dict(
        COMMON_EXPECTATIONS,
        model_key=model_key or None,
        server_debug_port_required=model_key in ("5745A", "5745B"),
        default_server_ip=DEFAULT_SERVER_IPS.get(model_key),
        originate_compatible=compatibility,
        originate_policy_source=(
            "configuration" if originate_compatible is not None else "model"
        ),
    )
