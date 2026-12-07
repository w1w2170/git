# 环境安装与运行

在本地 Windows 测试电脑上执行。下文命令均在项目根目录的 PowerShell 中运行；可在文件资源管理器地址栏输入 `powershell` 打开。

## 安装 Python

未安装 Python 时，下载 [Python 3.12 Windows 安装程序](https://www.python.org/downloads/release/python-31210/)（3.12 为最低版本，更高版本同样可用，当前在 3.14.10 上验证）。安装时勾选 **Add python.exe to PATH**，保留 **pip** 和 **tcl/tk and IDLE**，安装完成后重新打开终端。已有 Python 3.12 及以上可跳过此步。

## 安装依赖

```powershell
python --version
python -m pip install -r requirements/base.txt
python -m robot --version
```

Python 版本应为 `3.12.x` 或更高（低于 3.12 时菜单入口会直接报错退出），依赖版本以 [requirements/base.txt](../requirements/base.txt) 为准。安装依赖和运行测试应使用同一个 `python`。

## 准备本地设备配置

首次使用时复制[参数模板](../config/lab_example.py)，已有文件时保留原配置：

```powershell
Copy-Item config/lab_example.py config/lab_local.py
```

按现场情况填写 `config/lab_local.py`。准备 Console 线及对应 USB 串口驱动，串口编号可在设备管理器中查看；固定串口参数为 115200 / UTF-8。各专项的环境要求见[SNTP 用例规范](cases/SNTP.md)。

串口登录使用仓库统一凭据，个人现场配置和原始运行结果不提交仓库，具体规则见[本地数据](../CONTRIBUTING.md#本地数据)。该凭据文件为实验室共享，仅限实验网段使用；仓库对外提供或人员变动时应先轮换密码。

## 硬件回归

1. 关闭占用 Console 端口的串口终端。
2. 双击根目录 [runTests.cmd](../runTests.cmd)，允许 UAC 管理员权限请求；也可右键选择“以管理员身份运行”。
3. 在菜单中选择用例，点击“开始测试”；结束后点击“打开报告”或“打开结果目录”。

菜单按“测试领域 / 用例组 / 测试用例”组织，默认全选，各项独立选择与记录；打开菜单不会连接设备或操作服务。产品预期见[设备信息与产品预期](switchModels.md)。

点击名称或按空格切换选择，箭头展开／收起用例组，“全部取消”清除选择。“跳过”对应 Robot 的 SKIP，与“未选择”“未执行”分别记录，原因见报告与日志。

菜单图标为 [resources/app.ico](../resources/app.ico)，替换后重新打开菜单即可生效。

SNTP 测试可能临时停止占用 UDP 123 的 W32Time，并在结束后恢复原运行状态。测试器不修改防火墙、网卡或主机时间。

### 停止与恢复

点击“停止并恢复”并等待收尾，不要强制结束进程。测试会恢复受影响配置；恢复失败时停止后续硬件场景，需人工确认设备和服务状态后再运行。

结束后分别查看测试执行结果和恢复状态：红色失败提示或“需要确认”均须人工检查设备与服务，不能视为恢复成功；未进入硬件执行时显示无需恢复。状态依据见[结果判读](architecture.md#结果判读)。

设备固定使用北京时间（UTC+8），测试不修改时区，也不保存整机配置或重启设备。具体恢复要求见 [SNTP 用例规范](cases/SNTP.md)。

结果保存在 `results/hardware/<运行时间戳>/`，文件说明见[结果目录与日志](architecture.md#结果目录与日志)。

### 终端运行（可选）

打开测试菜单：

```powershell
python -X utf8 -m libraries.execution.entry
```

直接执行 Robot 时默认跳过硬件用例：

```powershell
$runStamp = Get-Date -Format "yyyyMMdd-HHmmss-fff"
python -X utf8 -m robot --pythonpath . --outputdir "results/manual/$runStamp" tests/sntp
```

真机执行需在管理员终端追加 `--variable hardware_enabled:True --variablefile config/lab_local.py`，并为每次运行使用新的结果目录。

## 本地开发验证

仅修改项目时需要开发依赖，日常运行无需安装：

```powershell
python -m pip install -r requirements/dev.txt
python -m ruff check .
python -m ruff format --check .
```

按修改范围执行相关检查：

```powershell
python -X utf8 -m unittest discover -s unit_tests -v
$runStamp = Get-Date -Format "yyyyMMdd-HHmmss-fff"
python -X utf8 -m robot --outputdir "results/smoke/$runStamp" tests/smoke
python -X utf8 -m robot --pythonpath . --console quiet --outputdir "results/disabled-hardware/$runStamp" tests/sntp
```

检查范围、纯文档修改和交付要求见[验证与评审](../CONTRIBUTING.md#验证与评审)。

## 常见问题

- 找不到 `python`：检查是否勾选 PATH 选项，并重新打开终端。
- 缺少 `tkinter`：重新运行 Python 安装程序，启用 **tcl/tk and IDLE**；可用 `python -m tkinter` 检查。
- 导入失败：确认使用同一个 `python`，重新按依赖清单安装。
