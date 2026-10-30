"""专项注册与运行准备；执行器只消费统一的 Robot 参数和报告标题。"""

from dataclasses import dataclass
from importlib import import_module
from pathlib import Path


@dataclass(frozen=True)
class Specialty:
    tag: str
    title: str
    preparation_module: str

    def prepare(self, output_root: Path, project_root: Path) -> list[str]:
        return import_module(self.preparation_module).prepare(
            output_root, project_root
        )


# 新增专项只在这里登记适配模块，无需修改执行器。
SPECIALTIES = (Specialty("sntp", "SNTP", "libraries.sntp.execution"),)


@dataclass(frozen=True)
class PreparedRun:
    variables: list[str]
    report_title: str
    log_title: str
    specialties: tuple[str, ...] = ()


def prepare_run(entries, selected_ids, output_root, project_root):
    tags = set().union(
        *(entry.tags for entry in entries if entry.test_id in selected_ids)
    )
    variables = ["hardware_enabled:True"]
    titles = []
    selected_specialties = []
    for specialty in SPECIALTIES:
        if specialty.tag in tags:
            variables.extend(specialty.prepare(output_root, project_root))
            titles.append(specialty.title)
            selected_specialties.append(specialty.tag)
    title = " / ".join(titles) or "自动化"
    return PreparedRun(
        variables,
        f"中科交换机{title}测试报告",
        f"中科交换机{title}执行日志",
        tuple(selected_specialties),
    )
