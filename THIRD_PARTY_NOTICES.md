# 第三方依赖说明

运行依赖见 [requirements/base.txt](requirements/base.txt)，开发检查额外使用 [requirements/dev.txt](requirements/dev.txt) 中的 Ruff；版本以清单为准，当前不打包依赖的二进制文件。

| 依赖 | 用途 | 许可与来源 |
| --- | --- | --- |
| Robot Framework | 运行 | Apache-2.0；[项目源码](https://github.com/robotframework/robotframework) |
| pySerial | 运行 | BSD，以实际安装包内文本为准；[项目源码](https://github.com/pyserial/pyserial) |
| Ruff | 开发检查 | MIT；[项目源码](https://github.com/astral-sh/ruff) |

引入第三方代码、升级或打包依赖时，保留来源与许可说明，核对实际随包文本并更新本文件。
