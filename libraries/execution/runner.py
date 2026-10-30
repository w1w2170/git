"""由菜单工作线程执行 Robot，记录进度、结果和完整收尾。"""

import json
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

from libraries.device.settings import PROJECT_ROOT
from libraries.errors import EnvironmentSetupError
from libraries.execution.identity import dataset_id
from libraries.execution.specialties import prepare_run
from libraries.run_evidence import (
    specialty_directory,
    update_run_metadata,
    write_json,
)


class ProgressOutput:
    """Robot 的控制台输出同时写本地文件和界面队列。"""

    encoding = "utf-8"

    def __init__(self, output_file, publish):
        self.output_file = output_file
        self.publish = publish

    def write(self, text):
        written_count = self.output_file.write(text)
        self.output_file.flush()
        if text:
            self.publish(dict(kind="console", text=text))
        return written_count

    def flush(self):
        self.output_file.flush()

    def isatty(self):
        return False


class ProgressListener:
    ROBOT_LISTENER_API_VERSION = 3

    def __init__(self, publish):
        self.publish = publish
        self.counts = dict(PASS=0, FAIL=0, SKIP=0)
        self.cleanup_errors = []

    def start_test(self, data, result):
        self.publish(
            dict(kind="testStarted", test_id=dataset_id(data), name=data.name)
        )

    def end_test(self, data, result):
        self.counts[result.status] = self.counts.get(result.status, 0) + 1
        self.publish(
            dict(
                kind="testEnded",
                test_id=dataset_id(data),
                status=result.status,
                message=result.message,
                counts=dict(self.counts),
            )
        )

    def start_suite(self, data, result):
        if data.setup:
            self.publish(
                dict(kind="stage", message="检查环境并准备 " + data.name)
            )

    def end_suite(self, data, result):
        if result.teardown and result.teardown.status == "FAIL":
            self.cleanup_errors.append(
                "套件收尾失败：" + result.teardown.message
            )
            self.publish(
                dict(
                    kind="stage",
                    message="套件收尾失败：" + result.teardown.message,
                )
            )


def _read_cleanup_summary(summary_path):
    """缺失或无效的专项记录必须保留为未知，不能沿用根目录旧汇总。"""
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        if (
            not isinstance(summary, dict)
            or summary.get("status") not in ("passed", "failed")
            or not isinstance(summary.get("errors"), list)
            or any(not isinstance(error, str) for error in summary["errors"])
        ):
            raise ValueError("恢复记录格式无效")
        summary = dict(status=summary["status"], errors=summary["errors"])
    except (OSError, UnicodeError, ValueError):
        summary = dict(
            status="unknown", errors=["未取得完整、有效的恢复结果记录。"]
        )
    if summary["status"] == "passed" and summary["errors"]:
        summary["status"] = "failed"
    return summary


def collect_cleanup_summary(
    output_root, robot_started, teardown_errors, specialties=()
):
    """汇总本轮所有选中专项，任一失败或缺证都不能记为恢复成功。"""
    if not robot_started:
        return dict(status="notRequired", errors=[], specialties={})
    summaries = {
        tag: _read_cleanup_summary(
            specialty_directory(output_root, tag) / "cleanupSummary.json"
        )
        for tag in specialties
    }
    errors = [
        f"{tag}：{error}"
        for tag, summary in summaries.items()
        for error in summary["errors"]
    ]
    errors.extend(teardown_errors)
    statuses = {summary["status"] for summary in summaries.values()}
    if teardown_errors or "failed" in statuses:
        status = "failed"
    elif not summaries or "unknown" in statuses:
        status = "unknown"
        if not summaries:
            errors.append("未取得所选硬件专项及其恢复结果记录。")
    else:
        status = "passed"
    return dict(status=status, errors=errors, specialties=summaries)


def collect_final_results(output_root):
    """套件收尾可回溯修改测试状态，必须使用 Robot 最终结果。"""
    from robot.api import ExecutionResult

    result = ExecutionResult(str(output_root / "output.xml"))
    counts = dict(PASS=0, FAIL=0, SKIP=0)
    tests = []

    def collect(suite):
        for test in suite.tests:
            counts[test.status] += 1
            tests.append(
                dict(
                    test_id=dataset_id(test),
                    status=test.status,
                    message=test.message,
                )
            )
        for child in suite.suites:
            collect(child)

    collect(result.suite)
    return counts, tests


def run_selected(entries, selected_ids, publish, stop_event, output_root=None):
    """由界面工作线程调用；此函数本身不会请求 UAC，也不强制终止设备操作。"""
    from robot import run

    from libraries.execution.catalog import SelectTests

    selected_ids = frozenset(selected_ids)
    known_ids = {entry.test_id for entry in entries}
    if not selected_ids or not selected_ids <= known_ids:
        raise ValueError("测试选择为空或包含未知用例。")
    output_root = (
        Path(output_root)
        if output_root is not None
        else (
            PROJECT_ROOT
            / "results/hardware"
            / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        )
    )
    # 不复用目录，防止取消请求或历史结果影响本轮。
    output_root.mkdir(parents=True, exist_ok=False)
    selection_data = [
        dict(
            test_id=entry.test_id,
            name=entry.name,
            selected=entry.test_id in selected_ids,
            selection="selected"
            if entry.test_id in selected_ids
            else "notSelected",
        )
        for entry in entries
    ]
    write_json(output_root / "selection.json", selection_data)
    write_json(
        output_root / "request.json",
        dict(
            process_id=os.getpid(),
            selected_ids=sorted(selected_ids),
            metadata_file="runMetadata.json",
        ),
    )
    publish(
        dict(
            kind="runStarted",
            output_directory=str(output_root),
            total=len(selected_ids),
        )
    )
    listener = ProgressListener(publish)
    completion = dict(
        exit_code=255,
        outcome="launcherFailure",
        counts=listener.counts,
        counts_final=False,
    )
    robot_started = False
    selected_specialties = ()
    try:
        update_run_metadata(output_root, project_directory=PROJECT_ROOT)
        if stop_event.is_set():
            completion.update(exit_code=0, outcome="cancelled")
            return completion
        publish(dict(kind="stage", message="检查测试参数和登录配置"))
        prepared = prepare_run(
            entries, selected_ids, output_root, PROJECT_ROOT
        )
        selected_specialties = prepared.specialties
        if stop_event.is_set():
            (output_root / "cancel.request").touch()
        with (output_root / "console.txt").open(
            "w", encoding="utf-8"
        ) as console_file:
            console_output = ProgressOutput(console_file, publish)
            # logger.console 使用原始标准流；统一接入菜单和本地记录。
            original_stdout, original_stderr = sys.__stdout__, sys.__stderr__
            try:
                sys.__stdout__, sys.__stderr__ = console_output, console_output
                robot_started = True
                exit_code = run(
                    str(PROJECT_ROOT / "tests"),
                    variable=prepared.variables,
                    prerunmodifier=SelectTests(selected_ids),
                    listener=listener,
                    outputdir=str(output_root),
                    stdout=console_output,
                    stderr=console_output,
                    console="quiet",
                    reporttitle=prepared.report_title,
                    logtitle=prepared.log_title,
                )
            finally:
                sys.__stdout__, sys.__stderr__ = (
                    original_stdout,
                    original_stderr,
                )
        counts, tests = collect_final_results(output_root)
        completion.update(
            exit_code=exit_code,
            outcome="cancelled" if stop_event.is_set() else "completed",
            counts=counts,
            tests=tests,
            counts_final=True,
        )
    except EnvironmentSetupError as error:
        completion.update(outcome="environmentFailure", message=str(error))
        publish(dict(kind="stage", message=str(error)))
    except BaseException as error:
        completion.update(message=str(error))
        (output_root / "launcherError.txt").write_text(
            traceback.format_exc(), encoding="utf-8"
        )
        publish(dict(kind="stage", message="启动失败：" + str(error)))
    finally:
        completion["cleanup"] = collect_cleanup_summary(
            output_root,
            robot_started,
            listener.cleanup_errors,
            selected_specialties,
        )
        if (
            completion["cleanup"]["status"] in ("failed", "unknown")
            and completion["exit_code"] == 0
        ):
            completion["exit_code"] = 1
        completion["success"] = bool(
            completion["outcome"] == "completed"
            and completion["counts_final"]
            and completion["exit_code"] == 0
            and completion["counts"]
            == dict(PASS=len(selected_ids), FAIL=0, SKIP=0)
            and completion["cleanup"]["status"] == "passed"
        )
        if robot_started:
            write_json(
                output_root / "cleanupSummary.json", completion["cleanup"]
            )
        write_json(output_root / "completion.json", completion)
        publish(
            dict(
                kind="runEnded",
                output_directory=str(output_root),
                **completion,
            )
        )
    return completion
