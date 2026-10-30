"""执行、设备通信及恢复流程共用的异常分类。"""


class EnvironmentSetupError(RuntimeError):
    """前置环境不满足，区别于设备功能断言。"""

    ROBOT_EXIT_ON_FAILURE = True


class CommunicationError(EnvironmentSetupError):
    """通信基线不成立，依赖它的协议场景不能继续。"""


class TesterError(RuntimeError):
    """测试器内部异常，完成恢复后停止，避免误报设备功能故障。"""

    ROBOT_EXIT_ON_FAILURE = True


class DeviceCommandError(AssertionError):
    """设备拒绝本应接受的命令。"""


class DeviceOutputError(AssertionError):
    """设备业务输出缺失、重复或不符合约定。"""


class ScenarioParameterError(EnvironmentSetupError):
    """用例编号或数据集参数无效，不能开始硬件操作。"""


class WaitTimeoutError(AssertionError):
    """观察窗口结束，区别于停止请求和判定过程中的其他异常。"""


class NotCoveredError(RuntimeError):
    """当前测量手段不足以判定行为，必须报告未覆盖。"""


class StopRequestedError(AssertionError):
    """收到本地停止请求后，清理当前场景并停止后续执行。"""

    ROBOT_EXIT_ON_FAILURE = True


class CleanupError(AssertionError):
    """无法确认设备已经恢复时，停止其余硬件场景。"""

    ROBOT_EXIT_ON_FAILURE = True
