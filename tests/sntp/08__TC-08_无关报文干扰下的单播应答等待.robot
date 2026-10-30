*** Settings ***
Documentation    无关报文干扰下的单播应答等待
...              交换机发出一次单播请求后，在本轮约3秒的应答等待期间插入无关报文。
...              分别检查无关报文之后仍能处理合法应答，以及持续无关报文不会重新开始应答等待。
...              各项先完成正常单播同步，再按真实请求安排本轮干扰。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 单播应答等待与无关报文
Test Tags        sntp    hardware    tc08

*** Test Cases ***
TC-08_单播_错误发送方端口报文后仍可处理本轮合法应答
    [Documentation]    操作：每次请求先发送一份带有错误发送方端口的无关报文，在请求发出2.5秒后发送匹配该请求的合法应答。
    ...    校时检查：合法时间源比原参考快0.5秒；至少两轮独立触发，核对无关报文先于各轮合法应答实际发出。
    ...    预期：至少两份合法应答实际发出，设备保持已同步、告警正常，独立检查确认实际完成校时。
    [Tags]    id:sntp.tc08.wrongport-thenvalid    unicast
    source=wrongPort    flow=thenValid

TC-08_单播_持续错误发送方端口报文不延长应答等待
    [Documentation]    操作：先正常应答一次，再对每轮请求安排35份带有错误发送方端口的报文，间隔0.1秒，不发送合法应答。
    ...    发送检查：核对至少两轮无关流量实际覆盖等待窗口；各轮至少30份且首末跨度不少于2.8秒。
    ...    预期：连续三轮失败且第三轮等待结束后进入超时守时；逐轮间隔为至少2秒且小于5.5秒，总上限18秒。
    [Tags]    id:sntp.tc08.wrongport-continuous    unicast
    source=wrongPort    flow=continuous

TC-08_单播_错误发送方地址报文后仍可处理本轮合法应答
    [Documentation]    操作：每次请求先发送一份带有错误发送方地址的无关报文，在请求发出2.5秒后发送匹配该请求的合法应答。
    ...    校时检查：合法时间源比原参考快0.5秒；至少两轮独立触发，核对无关报文先于各轮合法应答实际发出。
    ...    预期：至少两份合法应答实际发出，设备保持已同步、告警正常，独立检查确认实际完成校时。
    [Tags]    id:sntp.tc08.wrongip-thenvalid    unicast
    source=wrongIp    flow=thenValid

TC-08_单播_持续错误发送方地址报文不延长应答等待
    [Documentation]    操作：先正常应答一次，再对每轮请求安排35份带有错误发送方地址的报文，间隔0.1秒，不发送合法应答。
    ...    发送检查：核对至少两轮无关流量实际覆盖等待窗口；各轮至少30份且首末跨度不少于2.8秒。
    ...    预期：连续三轮失败且第三轮等待结束后进入超时守时；逐轮间隔为至少2秒且小于5.5秒，总上限18秒。
    [Tags]    id:sntp.tc08.wrongip-continuous    unicast
    source=wrongIp    flow=continuous

TC-08_单播_广播模式字段Mode=5报文后仍可处理本轮合法应答
    [Documentation]    操作：每次请求先发送一份带有广播模式字段Mode=5的无关报文，在请求发出2.5秒后发送匹配该请求的合法应答。
    ...    校时检查：合法时间源比原参考快0.5秒；至少两轮独立触发，核对无关报文先于各轮合法应答实际发出。
    ...    预期：至少两份合法应答实际发出，设备保持已同步、告警正常，独立检查确认实际完成校时。
    ...    说明：这里的广播模式只指报文Mode=5；报文仍发往本轮单播请求的地址和端口。
    [Tags]    id:sntp.tc08.5-thenvalid    unicast    broadcast
    source=mode5    flow=thenValid

TC-08_单播_持续广播模式字段Mode=5报文不延长应答等待
    [Documentation]    操作：先正常应答一次，再对每轮请求安排35份带有广播模式字段Mode=5的报文，间隔0.1秒，不发送合法应答。
    ...    发送检查：核对至少两轮无关流量实际覆盖等待窗口；各轮至少30份且首末跨度不少于2.8秒。
    ...    预期：连续三轮失败且第三轮等待结束后进入超时守时；逐轮间隔为至少2秒且小于5.5秒，总上限18秒。
    ...    说明：这里的广播模式只指报文Mode=5；报文仍发往本轮单播请求的地址和端口。
    [Tags]    id:sntp.tc08.5-continuous    unicast    broadcast
    source=mode5    flow=continuous
