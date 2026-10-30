*** Settings ***
Documentation    广播超时设置与断源检测
...              广播报文的轮询指数（Poll）决定设备显示的广播接收超时值，含义与单播请求周期不同。
...              Poll为0或1时还检查实际断源期限；其他代表值只核对配置显示，计时容差见用例规范。
...              各项先建立正常广播同步基线。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 广播超时设置与断源检测
Test Tags        sntp    hardware    tc06

*** Test Cases ***
TC-06_广播_Poll=0时超时设置为3秒并检查断源检测
    [Documentation]    操作：发送轮询指数Poll=0的有效广播。
    ...    预期：设备接收超时设置显示为3秒。
    ...    断源检查：从最后实际发出的有效广播计时，停止广播后按3秒门限检查不能过早或过晚超时；容差见用例规范。
    [Tags]    id:sntp.tc06.0    broadcast
    poll=0

TC-06_广播_Poll=1时超时设置为6秒且不受单播周期影响
    [Documentation]    操作：发送轮询指数Poll=1的有效广播。
    ...    预期：设备接收超时设置显示为6秒。
    ...    独立性检查：广播期间将单播请求周期先改为2秒、再改回1秒，查询确认生效；广播超时仍为6秒，观察期间不发单播请求。
    ...    断源检查：从最后实际发出的有效广播计时，停止广播后按6秒门限检查不能过早或过晚超时；容差见用例规范。
    [Tags]    id:sntp.tc06.1    unicast    broadcast
    poll=1

TC-06_广播_Poll=10时超时设置为3072秒（仅检查显示值）
    [Documentation]    操作：发送轮询指数Poll=10的有效广播。
    ...    预期：设备接收超时设置显示为3072秒。
    ...    范围：只检查显示值，不等待3072秒来验证实际断源期限。
    [Tags]    id:sntp.tc06.10    broadcast
    poll=10

TC-06_广播_Poll=-1时超时设置为96秒（仅检查显示值）
    [Documentation]    操作：发送轮询指数Poll=-1的有效广播。
    ...    预期：设备接收超时设置显示为96秒。
    ...    范围：不等待完整超时周期；越界Poll按本产品规则使用96秒。
    [Tags]    id:sntp.tc06.negative-1    broadcast
    poll=-1

TC-06_广播_Poll=11时超时设置为96秒（仅检查显示值）
    [Documentation]    操作：发送轮询指数Poll=11的有效广播。
    ...    预期：设备接收超时设置显示为96秒。
    ...    范围：不等待完整超时周期；越界Poll按本产品规则使用96秒。
    [Tags]    id:sntp.tc06.11    broadcast
    poll=11

TC-06_广播_版本字段为5的报文不改写超时设置
    [Documentation]    准备：完成Poll=0的广播同步，确认接收超时显示为3秒。
    ...    操作：持续发送Poll=10但版本字段为5的广播。
    ...    预期：设备报告时间源异常；首次处理时及继续观察5秒后，超时设置仍为3秒。
    ...    范围：只检查显示的超时值，不据此判断无效报文是否延长实际等待时间。
    [Tags]    id:sntp.tc06.invalid-version    broadcast
    invalid=version

TC-06_广播_发送时间戳全零的报文不改写超时设置
    [Documentation]    准备：完成Poll=0的广播同步，确认接收超时显示为3秒。
    ...    操作：持续发送Poll=10但发送时间戳全零的广播。
    ...    预期：设备报告时间源异常；首次处理时及继续观察5秒后，超时设置仍为3秒。
    ...    范围：只检查显示的超时值，不据此判断无效报文是否延长实际等待时间。
    [Tags]    id:sntp.tc06.invalid-zero    broadcast
    invalid=zero
