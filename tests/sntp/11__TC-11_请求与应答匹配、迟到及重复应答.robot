*** Settings ***
Documentation    请求与应答匹配、迟到及重复应答
...              请求回显时间戳（Originate）是应答中回填的请求发送时间，用来判断应答属于哪次请求。
...              前两项按产品预期配置检查零值与不匹配值；配置只决定本次测试预期，不切换设备兼容策略。
...              迟到及重复应答另检查之后的新正常报文仍能校时，不规定旧包必须接受或拒绝。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 请求应答匹配与迟到重复应答
Test Tags        sntp    hardware    tc11

*** Test Cases ***
TC-11_单播_应答中的请求回显时间为零时按产品策略处理
    [Documentation]    准备：完成正常单播同步。
    ...    操作：当前时间源前移0.5秒，发送请求回显时间戳为零的应答。
    ...    兼容预期：设备实际采纳这0.5秒偏移并保持同步。
    ...    严格关联预期：设备不采纳该偏移；改回正确回显后，新正常报文仍能实际校时。
    ...    策略来源：ORIGINATE_COMPATIBLE只指定测试预期，默认按型号选择；策略未知时本项未覆盖。
    [Tags]    id:sntp.tc11.zero    unicast    recovery
    path=zero

TC-11_单播_应答中的请求回显时间与请求不匹配时按产品策略处理
    [Documentation]    准备：完成正常单播同步。
    ...    操作：当前时间源前移0.5秒，发送请求回显时间戳与请求不匹配的应答。
    ...    兼容预期：设备实际采纳这0.5秒偏移并保持同步。
    ...    严格关联预期：设备不采纳该偏移；改回正确回显后，新正常报文仍能实际校时。
    ...    策略来源：ORIGINATE_COMPATIBLE只指定测试预期，默认按型号选择；策略未知时本项未覆盖。
    [Tags]    id:sntp.tc11.mismatch    unicast    recovery
    path=mismatch

TC-11_单播_迟到及重复应答后仍能处理新的校时报文
    [Documentation]    准备：完成正常单播同步，捕获一份真实请求。
    ...    操作：仅对该请求安排延迟3.2秒的应答和两份相同重复包，观察到该请求之后8秒。
    ...    发送检查：一份应答及两份重复包确已发出，且晚于该请求约3秒的应答等待期限。
    ...    恢复与预期：恢复正常流量，再将当前时间源前移0.5秒，确认至少两份新样本、同步状态及实际时钟变化。
    ...    范围：不规定旧包必须接受或拒绝，接收计数只用于诊断；本项不依赖请求回显兼容策略。
    [Tags]    id:sntp.tc11.lateduplicate    unicast    recovery
    path=lateDuplicate
