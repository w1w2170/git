"""读取与中文标题、文件位置无关的数据集稳定标识。"""

import re


def dataset_id(test):
    identifiers = [tag[3:] for tag in test.tags if tag.startswith("id:")]
    if len(identifiers) != 1 or not re.fullmatch(
        r"[a-z0-9]+(?:[.-][a-z0-9]+)*", identifiers[0]
    ):
        raise ValueError(
            f"{test.full_name} 必须有一个 id: 标签，"
            "标识只使用小写字母、数字、点和连字符。"
        )
    return identifiers[0]
