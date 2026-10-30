*** Settings ***
Documentation    时间跳变、时间源异常与1秒恢复门限
...              正常同步或发生时间跳变、时间源异常后，使用1秒恢复门限检查小偏差与较大偏差的处理。
...              各方向用约0.5秒可校正、约2秒不采纳的代表值验证，不验证恰好1秒时的等号边界。
...              源异常后继续无应答，也应保留源异常的恢复规则；步骤中的移动量均相对当前测试时间源。
...              各项先完成对应模式的正常同步；业务恢复均将相对设备的偏差缩小到约0.5秒，恢复正常报文并确认重新同步和实际校时。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 时间跳变与1秒恢复门限
Test Tags        sntp    hardware    tc09

*** Test Cases ***
TC-09_单播_可校正慢0.5秒的时间但拒绝再后移2秒
    [Documentation]    操作1：将时间源后移0.5秒，检查本轮校时偏差字段和独立设备时钟。
    ...    操作2：在该时间源上再后移2秒，持续观察5秒。
    ...    预期：0.5秒偏差可校正；约2秒跳变后进入时间跳变守时，告警N/Y/Y，持续报文不能使其重新同步。
    [Tags]    id:sntp.tc09.unicast-negative-1-tracking    unicast    recovery
    mode=unicast    direction=negative    path=tracking

TC-09_单播_时间源异常后即使超时仍拒绝慢2秒的时间
    [Documentation]    操作1：发送版本5报文触发时间源异常，再将时间源后移2秒并恢复正常格式报文，观察5秒。
    ...    操作2：继续停止报文至超过断源时间，再恢复同样的约2秒偏差。
    ...    预期：两次均不恢复同步，守时原因保持时间源异常，不能改用断源后的1小时恢复规则。
    [Tags]    id:sntp.tc09.unicast-negative-1-sourceerror    unicast    recovery
    mode=unicast    direction=negative    path=sourceError

TC-09_单播_可校正快0.5秒的时间但拒绝再前移2秒
    [Documentation]    操作1：将时间源前移0.5秒，检查本轮校时偏差字段和独立设备时钟。
    ...    操作2：在该时间源上再前移2秒，持续观察5秒。
    ...    预期：0.5秒偏差可校正；约2秒跳变后进入时间跳变守时，告警N/Y/Y，持续报文不能使其重新同步。
    [Tags]    id:sntp.tc09.unicast-1-tracking    unicast    recovery
    mode=unicast    direction=positive    path=tracking

TC-09_单播_时间源异常后即使超时仍拒绝快2秒的时间
    [Documentation]    操作1：发送版本5报文触发时间源异常，再将时间源前移2秒并恢复正常格式报文，观察5秒。
    ...    操作2：继续停止报文至超过断源时间，再恢复同样的约2秒偏差。
    ...    预期：两次均不恢复同步，守时原因保持时间源异常，不能改用断源后的1小时恢复规则。
    [Tags]    id:sntp.tc09.unicast-1-sourceerror    unicast    recovery
    mode=unicast    direction=positive    path=sourceError

TC-09_广播_可校正慢0.5秒的时间但拒绝再后移2秒
    [Documentation]    操作1：将时间源后移0.5秒，检查本轮校时偏差字段和独立设备时钟。
    ...    操作2：在该时间源上再后移2秒，持续观察5秒。
    ...    预期：0.5秒偏差可校正；约2秒跳变后进入时间跳变守时，告警N/Y/Y，持续报文不能使其重新同步。
    [Tags]    id:sntp.tc09.broadcast-negative-1-tracking    broadcast    recovery
    mode=broadcast    direction=negative    path=tracking

TC-09_广播_时间源异常后即使超时仍拒绝慢2秒的时间
    [Documentation]    操作1：发送版本5报文触发时间源异常，再将时间源后移2秒并恢复正常格式报文，观察5秒。
    ...    操作2：继续停止报文至超过断源时间，再恢复同样的约2秒偏差。
    ...    预期：两次均不恢复同步，守时原因保持时间源异常，不能改用断源后的1小时恢复规则。
    [Tags]    id:sntp.tc09.broadcast-negative-1-sourceerror    broadcast    recovery
    mode=broadcast    direction=negative    path=sourceError

TC-09_广播_可校正快0.5秒的时间但拒绝再前移2秒
    [Documentation]    操作1：将时间源前移0.5秒，检查本轮校时偏差字段和独立设备时钟。
    ...    操作2：在该时间源上再前移2秒，持续观察5秒。
    ...    预期：0.5秒偏差可校正；约2秒跳变后进入时间跳变守时，告警N/Y/Y，持续报文不能使其重新同步。
    [Tags]    id:sntp.tc09.broadcast-1-tracking    broadcast    recovery
    mode=broadcast    direction=positive    path=tracking

TC-09_广播_时间源异常后即使超时仍拒绝快2秒的时间
    [Documentation]    操作1：发送版本5报文触发时间源异常，再将时间源前移2秒并恢复正常格式报文，观察5秒。
    ...    操作2：继续停止报文至超过断源时间，再恢复同样的约2秒偏差。
    ...    预期：两次均不恢复同步，守时原因保持时间源异常，不能改用断源后的1小时恢复规则。
    [Tags]    id:sntp.tc09.broadcast-1-sourceerror    broadcast    recovery
    mode=broadcast    direction=positive    path=sourceError
