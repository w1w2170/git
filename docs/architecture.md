# 分层职责与证据

本文维护分层职责和实现要求；当前实现状态统一见 [README](../README.md#当前能力与验证边界)。

## 目录与调用方向

硬件执行方向：`runTests.cmd → libraries.execution.entry → menu.py → runner.py → Robot → 专项场景 → 设备／协议工具`。

| 位置 | 职责 | 维护边界 |
| --- | --- | --- |
| `tests/` | 描述业务场景，标记用例编号及标签 | 复杂协议操作、业务断言和恢复由 Python 场景执行 |
| `resources/` | 专项共用流程与硬件启用保护 | 仅提取实际复用的关键字，不增加空关键字 |
| `libraries/execution/` | 管理员入口、菜单、停止请求与 Robot 执行；`catalog.py` 发现用例 | 专项自管参数与环境准备，执行器不直接依赖具体专项 |
| `libraries/device/` | 共用串口交互、固定设置与凭据读取 | 不依赖具体协议的环境或场景模块 |
| `libraries/lab_settings.py` | 设备连接与测试电脑网络参数的读取、基础格式校验 | 按调用方声明读取字段，各专项决定必填要求与地址关系 |
| `libraries/sntp/` | SNTP 产品解析、专项参数约束、环境与 Robot 适配 | 协议报文工具继续独立维护于 `protocols/` |
| `libraries/sntp/scenarios/` | 配置、同步、报文、恢复、服务端、稳定性和时间边界场景 | 各模块接收同一执行上下文，连接、等待、证据和恢复保持集中 |
| `libraries/errors.py`、`run_evidence.py` | 共用异常分类及运行追溯 | 共用异常不依赖协议模块 |
| `protocols/` | 报文构造、解析、时钟和服务器生命周期 | 独立于 Robot Framework 和交换机 CLI |
| `config/` | 统一串口凭据和本地现场参数 | 凭据由 Git 跟踪，个人现场配置单独管理 |
| `unit_tests/`、`tests/smoke/` | 单元、离线集成和无硬件冒烟检查 | 不连接真实设备，产品输出样例维护于 `unit_tests/fixtures/` |
| `docs/cases/` | 用例的参数、断言、失败条件与恢复要求 | 作为用例详细规范的维护位置 |

入口在同一管理员会话中显示菜单并执行测试。硬件用例通过 `hardware` 和独立 `id:` 标签发现，不维护另一份用例列表；缺失或重复 ID 会阻止执行。Robot 筛选保留父套件的准备与收尾。标签维护规则见[Robot 数据集](../CONTRIBUTING.md#robot-数据集)。

### SNTP 专项实现

`library.py` 对接 Robot，`scenarios/` 组织业务，`rig.py` 编排设备与时间源；测时和恢复分别由 `clock_observer.py`、`recovery_manager.py` 负责。场景编号、Robot 名称与标签不由 Python 文件布局决定。

`execution.py` 提供 SNTP 运行准备；新增专项在 `libraries/execution/specialties.py` 注册准备适配。

`datasets.py` 定义业务关键字、具名参数及场景映射，动态接口沿用同一签名；准备硬件前检查源文件定义，直接 Python 调用由 `scenarios/variants.py` 校验。`scenarios/dispatch.py` 分派用例组，`scenarios/observations.py` 集中判定异常流量关联、时间误差与证据。

目录与单文件执行遵循[共用生命周期](../CONTRIBUTING.md#robot-数据集)，子套件复用上下文；每项业务结果和恢复在同一场景入口内完成。

`evidence.py` 记录串口与 SNTP 事件，`checks.py` 提供离线校验，`measurement.py` 约束时钟相位与请求周期，`product.py` 处理 CLI 解析和配置命令。

## 协议与服务实现要求

协议工具按对应协议处理字段、边界和请求响应关联。SNTP 时间源正确处理 Originate、Receive、Transmit 时间戳，参考时间随时间推进并记录来源。

服务必须支持受控启动、就绪通知、错误传递和停止。监听成功后才能配置设备；主时间源和所有活动附加源的后台异常均须使前台用例失败，保留来源与原异常，区分环境故障和测试器内部错误。正常与异常流量按专项设计，扩展能力另行声明支持范围。

SNTP 取消待发任务后，旧请求回调和重复包不得重新排队；模式切换按约定保留或取消待发任务。调度顺序、配置代次与锁约束见 [server.py](../protocols/sntp/server.py)。

## 设备执行要求

共用串口层处理登录、提示符、回显、分页、错误及执行／配置／debug 视图。连接时残留在 `debug>`，须先以 `top` 返回特权执行视图并确认提示符；debug 视图也支持以 `configure terminal` 直接进入配置视图，未到达目标视图必须报错。各专项按[身份记录顺序](switchModels.md#身份记录与执行范围)建立配置快照。

状态解析须区分业务成功、未就绪、错误、未知状态和缺失／重复字段，不得将非成功状态转换为成功。

`cancel.request` 触发有收尾的停止。恢复及失败处理遵循[验证与评审](../CONTRIBUTING.md#验证与评审)，SNTP 的具体恢复范围见[结论与收尾](cases/SNTP.md#结论与收尾)。

进程与路径约定见[团队维护指南](../CONTRIBUTING.md#运行与路径)。调用外部进程时传递独立参数，并明确工作目录、超时、退出码和输出断言。

SNTP 状态等待超时以独立异常保留最后状态和证据位置；停止请求与清理失败保持原异常身份。恢复抛错仍记录业务结果，以清理失败停止后续场景；套件关闭逐项尝试恢复设备、停止时间源、关闭串口和恢复服务，诊断或证据写盘失败不能中断资源释放。

## 结果目录与日志

本地执行使用独立的 `results/<执行类型>/<运行标识>/`。菜单硬件入口的共用记录及 SNTP 证据如下；文件随执行阶段生成，提前失败或进程意外退出时可能不齐全。

| 文件 | 生成方 | 生成阶段与内容 |
| --- | --- | --- |
| `selection.json` | 共用执行器 | 创建结果目录后保存完整目录及选择状态；未选择项为 `notSelected` |
| `request.json` | 共用执行器 | 创建结果目录后保存进程与所选用例 |
| `runMetadata.json` | 共用记录函数，执行器与专项调用 | 启动检查时记录代码与环境，随后补入现场参数、设备身份及产品预期 |
| `completion.json` | 共用执行器 | 执行状态、退出码、最终计数、逐项状态及恢复汇总 |
| `cleanupSummary.json` | 共用执行器 | 菜单执行结束后聚合所有选中专项的清理状态，保留各专项结果及套件收尾错误 |
| `specialties/<专项>/cleanupSummary.json` | 对应专项 | 所属套件关闭后记录本专项恢复及资源清理结果，包含此前用例和准备阶段的清理失败 |
| `launcherError.txt` | 共用执行器 | 启动器捕获未分类异常时保存调用栈 |
| `console.txt` | 共用执行器 | 调用 Robot 前创建，保存控制台日志 |
| `report.html`、`log.html`、`output.xml` | Robot | 输出阶段生成统计、关键字细节和机器可读结果 |
| `deviceVersion.txt` | 当前由 SNTP 硬件上下文生成 | 读取设备版本后保存原始输出 |
| `serial.jsonl` | 当前由 SNTP 记录器接收共用串口事件 | 脱敏命令、响应及耗时；失败时记录已收响应、`completed=false` 和异常类型；错误响应附 `prompt_recovery` 恢复状态，不记录登录过程 |
| `sntp.jsonl` | SNTP 记录器 | SNTP 准备与执行期间记录配置、报文、观察和恢复事件 |
| `specialties/sntp/caseResults.json` | SNTP 场景入口 | 已执行数据集收尾时更新业务结果、最终结果、原因和清理错误；其他专项使用各自目录 |

`runMetadata.json` 汇总 Git 提交、分支与修改状态、源码 SHA-256、Python、系统及实际依赖版本、固定与现场参数、设备身份和本轮产品预期。身份缺失值及原始版本见[身份记录](switchModels.md#身份记录与执行范围)；没有 Git 或尚无首次提交时，Git 字段可为 null，源码摘要仍可用。

源码摘要排除统一凭据文件与个人配置，运行参数按明确字段保存，不包含登录用户名和密码。

运行摘要以 `schema_version` 标记格式版本；版本 2 将专项参数与扩展保存在 `specialties.<专项>` 中，例如 `specialties.sntp.settings` 和 `specialties.sntp.expectations`。共用代码、环境与设备身份保留在根层，同名专项参数互不覆盖。内部参数和报告字段采用 `snake_case`，设备原始 CLI 字段保持产品输出形式。

新增专项须在注册表登记准备适配，使用共用写入函数将逐项结果和清理记录放入自己的 `specialties/<专项>/` 目录。准备适配仅校验参数和保存摘要，不操作硬件；硬件操作及恢复由 Robot 套件管理。未选中的专项不参与本轮清理汇总。

### 结果判读

`completion.json` 的 `outcome` 为 `completed` 只表示 Robot 已返回，测试失败时也可能出现。其他值包括 `cancelled`、`environmentFailure` 和 `launcherFailure`。`exit_code=0` 也可能对应全部跳过或执行前取消，应结合 Robot 的 PASS／FAIL／SKIP 计数、失败原因及套件收尾判断。

套件收尾可能改变先前结果，最终以 `completion.json` 的 `counts` 和 `tests` 为准；`counts_final=false` 表示尚未取得最终结果。

`success=true` 仅表示所有选中数据集最终均为 PASS、未取消、退出码为零且所有所选专项清理成功；全部跳过、部分未覆盖或执行前取消均为 false。

其中 `cleanup` 单独记录恢复状态与错误，并在 `specialties` 下保留各专项结论：`passed` 表示所有选中专项均取得实际清理完成记录；`failed` 表示任一专项存在恢复、资源释放或套件收尾失败，不能被其他专项成功覆盖；`notRequired` 表示尚未调用 Robot，未进入硬件执行；`unknown` 表示已调用 Robot 但任一选中专项缺少完整、有效的恢复记录。界面对 `failed` 显示红色提示，对 `unknown` 提示人工确认；清理失败或未知时退出码均不得为零。执行器只读取本轮所选专项的独立记录，不使用根目录旧汇总替代专项证明。直接运行 Robot 时查看对应专项的清理记录，根目录汇总由菜单执行器生成。

SNTP 的 `specialties/sntp/caseResults.json` 按数据集区分以下字段：

| 字段 | 含义 |
| --- | --- |
| `test_outcome` | 清理前的业务结果：`passed`、`functionalFailure`、`environmentFailure`、`testerFailure`、`notCovered` 或 `cancelled` |
| `cleanup_errors` | 清理错误列表；为空表示该数据集清理未报错 |
| `outcome` | 最终结果；有清理错误时为 `cleanupFailure`，否则沿用 `test_outcome` |

`notCovered` 在 Robot 中为 SKIP，菜单统一显示“跳过”，具体未覆盖原因保留在报告中；业务失败或清理失败为 FAIL。未启用硬件也会产生 SKIP，但不会执行数据集；`selection.json` 中的 `notSelected` 不计为通过或跳过。套件准备失败时可能没有数据集结果，套件收尾失败也必须影响运行结论。

`testerFailure` 表示测试器内部异常，保留异常类型与调用栈，恢复后停止后续场景。设备业务输出不符属于功能失败，准备阶段无法建立初始配置快照属于环境失败。

### 证据关联

稳定 ID 写入专项 `caseResults.json` 的 `test_id` 和事件的 `case_id`；数据集结果中的 `case_id` 则记录 `TC-01` 等用例组编号，用于关联菜单选择、进度事件与历史结果。

原配置字段及恢复结果记录在 `sntp.jsonl` 中。只有实际发出的报文记录才证明发送，调度事件不能代替；设备接收与同步还需串口证据。SNTP 判定见[用例规范](cases/SNTP.md#基线与证据)。

日志使用用例编号、阶段、动作和判定，例如 `[TC-01][配置] 测试服务器配置已回读确认`。这是格式约定，不是实测记录。失败原因要能区分命令拒绝、无报文、状态超时、时间源不符、时间误差及恢复失败。

原始结果保存与示例共享要求见[团队维护指南](../CONTRIBUTING.md#文档与报告)。`.gitignore` 为示例报告保留的例外规则不代表已完成脱敏。
