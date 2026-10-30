"""保存可复现的代码版本、设备信息和本轮配置摘要。"""

import hashlib
import json
import os
import platform
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from libraries.device.settings import PROJECT_ROOT
from libraries.lab_settings import METADATA_FIELDS as LAB_METADATA_FIELDS

RECORDED_SETTING_FIELDS = (
    *LAB_METADATA_FIELDS,
    "command_timeout_seconds",
)


def write_json(file_path, data):
    """写完并关闭同目录临时文件后替换，失败时保留上一份有效摘要。"""
    file_path = Path(file_path)
    payload = json.dumps(data, ensure_ascii=False, indent=4) + "\n"
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=file_path.parent,
            prefix=f".{file_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(payload)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, file_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def specialty_directory(output_directory, specialty):
    """专项文件使用独立目录，名称不能越出本轮结果目录。"""
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", specialty):
        raise ValueError("专项标识只能包含小写字母、数字、下划线和连字符。")
    return Path(output_directory) / "specialties" / specialty


def write_specialty_json(output_directory, specialty, file_name, data):
    directory = specialty_directory(output_directory, specialty)
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / file_name, data)


def collect_runtime_versions():
    """查询实际安装版本；未安装的开发工具记录为空。"""
    dependencies = {}
    for package_name in ("robotframework", "pyserial", "ruff"):
        try:
            dependencies[package_name] = version(package_name)
        except PackageNotFoundError:
            dependencies[package_name] = None
    return dict(
        python_version=platform.python_version(),
        platform=platform.platform(),
        dependencies=dependencies,
    )


def _git_text(project_directory, arguments):
    try:
        result = subprocess.run(
            ["git", *arguments],
            cwd=project_directory,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def collect_code_version(project_directory):
    """无 Git 或尚未首次提交时，仍通过源码摘要标识当前测试代码。"""
    project_directory = Path(project_directory)
    source_files = []
    for directory_name in (
        "libraries",
        "protocols",
        "resources",
        "tests",
        "requirements",
        "config",
    ):
        directory = project_directory / directory_name
        for file_path in directory.rglob("*"):
            if (
                file_path.is_file()
                and "__pycache__" not in file_path.parts
                and file_path.name
                not in ("lab_local.py", "consoleCredentials.json")
            ):
                source_files.append(file_path)
    launcher_path = project_directory / "runTests.cmd"
    if launcher_path.is_file():
        source_files.append(launcher_path)
    source_hash = hashlib.sha256()
    for file_path in sorted(source_files):
        source_hash.update(
            file_path.relative_to(project_directory).as_posix().encode("utf-8")
            + b"\0"
        )
        source_hash.update(file_path.read_bytes() + b"\0")
    status_text = _git_text(
        project_directory,
        ["status", "--porcelain", "--untracked-files=normal"],
    )
    return dict(
        git_commit=_git_text(
            project_directory, ["rev-parse", "--verify", "HEAD"]
        ),
        git_branch=_git_text(
            project_directory, ["symbolic-ref", "--quiet", "--short", "HEAD"]
        ),
        git_dirty=bool(status_text) if status_text is not None else None,
        source_sha256=source_hash.hexdigest(),
        source_file_count=len(source_files),
    )


def update_run_metadata(
    output_directory,
    *,
    project_directory=None,
    settings=None,
    setting_fields=None,
    device=None,
    extensions=None,
    specialty=None,
):
    """只保存指定现场字段，按专项隔离参数与扩展；凭据不进入摘要。"""
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    metadata_path = output_directory / "runMetadata.json"
    if metadata_path.is_file():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    else:
        metadata = dict(
            schema_version=2,
            started_utc=datetime.now(timezone.utc).isoformat(),
            code=collect_code_version(
                project_directory
                if project_directory is not None
                else PROJECT_ROOT
            ),
            runtime=collect_runtime_versions(),
        )
    target = metadata
    if specialty is not None:
        metadata["schema_version"] = 2
        target = metadata.setdefault("specialties", {}).setdefault(
            specialty, {}
        )
    if settings is not None:
        target.setdefault("settings", {}).update(
            {
                name: settings[name]
                for name in (
                    RECORDED_SETTING_FIELDS
                    if setting_fields is None
                    else setting_fields
                )
                if name in settings and name not in ("username", "password")
            }
        )
    if device is not None:
        metadata["device"] = dict(
            device, version_text_file="deviceVersion.txt"
        )
    if extensions is not None:
        protected = {
            "schema_version",
            "started_utc",
            "code",
            "runtime",
            "settings",
            "device",
            "specialties",
        }
        if protected.intersection(extensions):
            raise ValueError("专项扩展不能覆盖共用运行摘要字段。")
        target.update(extensions)
    write_json(metadata_path, metadata)
    return metadata
