"""稳定用例编号与场景实现的显式对应关系。"""

from libraries.errors import ScenarioParameterError
from libraries.sntp.scenarios import (
    configuration,
    device_server,
    packets,
    recovery,
    stability,
    synchronization,
    time_boundaries,
)

SCENARIOS = {
    "TC-01": configuration.run_configuration,
    "TC-02": synchronization.run_unicast,
    "TC-03": synchronization.run_request_interval,
    "TC-04": synchronization.run_unicast_timeout,
    "TC-05": synchronization.run_broadcast,
    "TC-06": synchronization.run_poll,
    "TC-07": packets.run_invalid_packets,
    "TC-08": packets.run_receive_deadlines,
    "TC-09": recovery.run_strict_recovery,
    "TC-10": recovery.run_holdover,
    "TC-11": packets.run_association,
    "TC-12": configuration.run_switches,
    "TC-13": device_server.run_device_server,
    "TC-14": synchronization.run_transitions,
    "TC-15": stability.run_stability,
    "TC-16": time_boundaries.run_time_boundaries,
}


def run_scenario(rig, case_id, variant):
    try:
        scenario = SCENARIOS[case_id]
    except (KeyError, TypeError):
        raise ScenarioParameterError(
            f"未知 SNTP 用例编号：{case_id!r}"
        ) from None
    return scenario(rig, variant)
