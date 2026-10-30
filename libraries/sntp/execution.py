"""SNTP 菜单执行适配：加载现场参数、检查凭据并保存运行参数。"""

from libraries.device.settings import require_credentials
from libraries.run_evidence import update_run_metadata
from libraries.sntp.settings import (
    ENVIRONMENT_FIELDS,
    METADATA_FIELDS,
    OPTIONAL_FIELDS,
    load_hardware_settings,
)


def prepare(output_root, project_root):
    settings = load_hardware_settings(project_root / "config/lab_local.py")
    require_credentials()
    update_run_metadata(
        output_root,
        project_directory=project_root,
        settings=settings,
        setting_fields=METADATA_FIELDS,
        specialty="sntp",
    )
    return [
        f"{name}:{settings[name]}"
        for name in (*ENVIRONMENT_FIELDS, *OPTIONAL_FIELDS)
        if settings.get(name) is not None
    ]
