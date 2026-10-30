"""Robot 硬件套件入口：必填环境准备、场景结果和恢复。"""

import time
import traceback

from robot.api import logger
from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn, RobotNotRunningError
from robot.running import TestSuiteBuilder

from libraries.errors import (
    CleanupError,
    EnvironmentSetupError,
    NotCoveredError,
    StopRequestedError,
    TesterError,
)
from libraries.run_evidence import write_specialty_json
from libraries.sntp.datasets import (
    DATASET_KEYWORDS,
    keyword_arguments,
    resolve_dataset,
    validate_suite,
)
from libraries.sntp.descriptions import OUTCOME_LABELS
from libraries.sntp.models import CaseResult
from libraries.sntp.scenarios import ScenarioRig
from libraries.sntp.scenarios.variants import validate_variant
from libraries.sntp.settings import ENVIRONMENT_FIELDS, validate_settings


def as_boolean(value):
    if isinstance(value, bool):
        return value
    if str(value).lower() in ("true", "yes", "1"):
        return True
    if str(value).lower() in ("false", "no", "0", "none", ""):
        return False
    raise ValueError(f"不是有效布尔参数：{value!r}")


@library(scope="GLOBAL", auto_keywords=False)
class SntpLibrary:
    def __init__(self):
        self.rig = None
        self.results = []
        self.owner_suite = None
        self.cleanup_errors = []

    def get_keyword_names(self):
        return ["准备 SNTP 硬件套件", "关闭 SNTP 硬件套件", *DATASET_KEYWORDS]

    def get_keyword_arguments(self, name):
        return keyword_arguments(name) if name in DATASET_KEYWORDS else []

    def get_keyword_documentation(self, name):
        if name in DATASET_KEYWORDS:
            return DATASET_KEYWORDS[name].__doc__
        return "共用套件生命周期；由最先准备硬件的套件负责最终释放。"

    def run_keyword(self, name, arguments, named_arguments=None):
        if name == "准备 SNTP 硬件套件":
            return self.prepare_hardware()
        if name == "关闭 SNTP 硬件套件":
            return self.close_hardware()
        case_id, variant = resolve_dataset(name, arguments, named_arguments)
        return self.run_scenario(case_id, variant)

    def variable(self, variable_name, default=None):
        return BuiltIn().get_variable_value(
            "${" + variable_name + "}", default
        )

    @keyword("准备 SNTP 硬件套件")
    def prepare_hardware(self):
        source = self.variable("SUITE SOURCE")
        if source:
            validate_suite(TestSuiteBuilder().build(str(source)))
        if not as_boolean(self.variable("hardware_enabled", False)):
            BuiltIn().skip(
                "未显式启用 hardware_enabled，本轮不连接设备、不占用 UDP 123。"
            )
        if self.rig is not None:
            self.rig.check_cancelled()
            return
        settings = validate_settings(
            {
                **{
                    field_name: self.variable(field_name)
                    for field_name in ENVIRONMENT_FIELDS
                },
                "originate_compatible": self.originate_policy(),
            }
        )
        self.owner_suite = self.variable("SUITE NAME")
        self.rig = ScenarioRig(settings, self.variable("OUTPUT DIR"))
        self.rig.stage_logger = lambda message: logger.info(
            message, also_console=True
        )
        try:
            self.rig.open()
            logger.console("[SNTP][准备] 检查单播通信基线")
            self.rig.baseline()
            try:
                cleanup_errors = self.rig.restore()
            except BaseException as error:
                self.cleanup_errors.append(
                    f"通信基线检查后的恢复异常：{error}"
                )
                raise
            if cleanup_errors:
                raise CleanupError(
                    f"通信基线检查后的恢复失败：{cleanup_errors}"
                )
        except CleanupError as error:
            self.cleanup_errors.append(str(error))
            raise
        except EnvironmentSetupError:
            raise
        except OSError as error:
            raise EnvironmentSetupError(
                f"本地硬件参数无效：{error}"
            ) from error
        except (AssertionError, TesterError):
            raise
        except Exception as error:
            raise TesterError(
                f"套件准备发生测试器内部错误：{type(error).__name__}：{error}"
            ) from error

    def originate_policy(self):
        value = self.variable("originate_compatible")
        if isinstance(value, str):
            values = {"true": True, "false": False, "none": None}
            if value.lower() not in values:
                raise EnvironmentSetupError(
                    "ORIGINATE_COMPATIBLE 只能为 True、False 或 None。"
                )
            return values[value.lower()]
        return value

    @keyword("执行 SNTP 场景")
    def run_scenario(self, case_id, variant="default"):
        """按数据集执行中文场景，分别记录业务结论与原配置恢复结果。"""
        validate_variant(case_id, variant)
        if self.rig is None:
            raise EnvironmentSetupError("SNTP 硬件套件没有完成准备。")
        try:
            scenario_name = self.variable("TEST NAME", case_id)
        except RobotNotRunningError:
            scenario_name = case_id
        self.rig.case_id = case_id
        try:
            tags = self.variable("TEST TAGS", [])
        except RobotNotRunningError:
            tags = []
        identifiers = [tag[3:] for tag in tags if tag.startswith("id:")]
        test_id = identifiers[0] if identifiers else f"{case_id}/{variant}"
        self.rig.recorder.current_case = test_id
        started_at = time.monotonic()
        result_data: CaseResult = dict(
            case_id=case_id,
            dataset=variant,
            test_id=test_id,
            name=scenario_name,
            outcome="passed",
            cleanup_errors=[],
            started_utc=time.time(),
        )
        test_error = None
        try:
            self.rig.check_cancelled()
            logger.info(
                f"[{case_id}][执行] {scenario_name}", also_console=True
            )
            self.rig.run_scenario(case_id, variant)
        except NotCoveredError as error:
            result_data.update(outcome="notCovered", reason=str(error))
            test_error = error
        except BaseException as error:
            if isinstance(error, CleanupError):
                self.cleanup_errors.append(str(error))
            result_data.update(
                outcome="cancelled"
                if isinstance(error, StopRequestedError)
                else "environmentFailure"
                if isinstance(error, EnvironmentSetupError)
                else "functionalFailure"
                if isinstance(error, (AssertionError, TimeoutError))
                else "testerFailure",
                reason=str(error),
                error_type=type(error).__name__,
            )
            if result_data["outcome"] == "testerFailure":
                result_data["traceback"] = traceback.format_exc()
            logger.debug(traceback.format_exc())
            test_error = error
        finally:
            self._finish_case(result_data, started_at, test_error)
        cleanup_errors = result_data["cleanup_errors"]
        if cleanup_errors:
            raise CleanupError(
                "原测试结果="
                f"{OUTCOME_LABELS[result_data['test_outcome']]}，"
                f"原因={result_data.get('reason', '')}；"
                f"清理失败={cleanup_errors}"
            ) from test_error
        if isinstance(test_error, NotCoveredError):
            BuiltIn().skip(str(test_error))
        if test_error is not None:
            internal_failure = result_data["test_outcome"] == "testerFailure"
            if internal_failure and not isinstance(test_error, TesterError):
                raise TesterError(
                    f"测试器内部错误：{type(test_error).__name__}：{test_error}"
                ) from test_error
            raise test_error

    def _finish_case(self, result_data, started_at, test_error):
        cleanup_errors = result_data["cleanup_errors"]
        try:
            cleanup_errors.extend(self.rig.restore())
        except BaseException as error:
            cleanup_errors.append(f"恢复流程异常：{error}")
        result_data.update(
            duration_seconds=time.monotonic() - started_at,
            ended_utc=time.time(),
            test_outcome=result_data["outcome"],
        )
        if cleanup_errors:
            result_data["outcome"] = "cleanupFailure"
        self.results.append(result_data)
        self._save_case_results(result_data)
        self._log_case_result(result_data, test_error)

    def _save_case_results(self, result_data):
        try:
            self.rig.recorder(dict(kind="caseResult", result=result_data))
        except Exception as error:
            result_data["cleanup_errors"].append(f"结果事件保存失败：{error}")
            result_data["outcome"] = "cleanupFailure"
        try:
            write_specialty_json(
                self.rig.recorder.output_root,
                "sntp",
                "caseResults.json",
                self.results,
            )
        except Exception as error:
            result_data["cleanup_errors"].append(f"结果摘要保存失败：{error}")
            result_data["outcome"] = "cleanupFailure"

    def _log_case_result(self, result_data, test_error):
        case_id = result_data["case_id"]
        logger.info(
            f"[{case_id}][业务判定] "
            f"{OUTCOME_LABELS[result_data['test_outcome']]}"
            + (f"：{test_error}" if test_error is not None else ""),
            also_console=True,
        )
        cleanup_errors = result_data["cleanup_errors"]
        cleanup_message = (
            "清理失败：" + "；".join(cleanup_errors)
            if cleanup_errors
            else "清理检查完成。"
        )
        logger.info(
            f"[{case_id}][最终结论] "
            f"{OUTCOME_LABELS[result_data['outcome']]}；{cleanup_message}",
            also_console=True,
        )

    @keyword("关闭 SNTP 硬件套件")
    def close_hardware(self):
        if self.rig and self.owner_suite == self.variable("SUITE NAME"):
            output_root = self.rig.recorder.output_root
            cleanup_errors = []
            try:
                cleanup_errors = self.rig.close()
            except BaseException as error:
                cleanup_errors.append(f"套件收尾异常：{error}")
                raise
            finally:
                self.rig = None
                self.owner_suite = None
                self.cleanup_errors.extend(cleanup_errors)
                self.cleanup_errors.extend(
                    error
                    for result in self.results
                    for error in result["cleanup_errors"]
                )
                # 最后收尾成功不能覆盖本轮先前发生的恢复或清理失败。
                write_specialty_json(
                    output_root,
                    "sntp",
                    "cleanupSummary.json",
                    dict(
                        status="failed" if self.cleanup_errors else "passed",
                        errors=list(dict.fromkeys(self.cleanup_errors)),
                    ),
                )
            if self.cleanup_errors:
                raise CleanupError(f"本轮清理失败：{self.cleanup_errors}")
