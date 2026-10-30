*** Settings ***
Documentation    断源后的校时恢复与1小时偏差限制
...              已同步设备收不到有效时间后进入超时守时，恢复时使用1小时（3600秒）偏差门限。
...              用正负3590秒和3610秒检查门限两侧，另检查时间跳变转为超时后的恢复；不验证精确等号边界。
...              业务恢复期间保持客户端运行，测试结束的原配置恢复另由共用收尾负责。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 断源后的1小时恢复门限
Test Tags        sntp    hardware    tc10

*** Test Cases ***
TC-10_单播_断源后接受慢3590秒的时间源
    [Documentation]    准备：正常同步后停止正常报文至超时守时，期间保持客户端运行。
    ...    操作：恢复比主机UTC慢3590秒的时间源。
    ...    预期：8秒内重新同步，告警正常，独立检查确认设备时钟跟随恢复后的参考。
    [Tags]    id:sntp.tc10.unicast-negative-3590    unicast    recovery
    mode=unicast    offset=-3590

TC-10_单播_断源后接受快3590秒的时间源
    [Documentation]    准备：正常同步后停止正常报文至超时守时，期间保持客户端运行。
    ...    操作：恢复比主机UTC快3590秒的时间源。
    ...    预期：8秒内重新同步，告警正常，独立检查确认设备时钟跟随恢复后的参考。
    [Tags]    id:sntp.tc10.unicast-3590    unicast    recovery
    mode=unicast    offset=3590

TC-10_单播_断源后拒绝慢3610秒的时间源
    [Documentation]    准备：正常同步后停止正常报文至超时守时，期间保持客户端运行。
    ...    操作：恢复比主机UTC慢3610秒的时间源。
    ...    预期：至少两份新报文实际发出后仍保持超时守时，设备不跟随超出1小时限制的错误时间。
    [Tags]    id:sntp.tc10.unicast-negative-3610    unicast    recovery
    mode=unicast    offset=-3610

TC-10_单播_断源后拒绝快3610秒的时间源
    [Documentation]    准备：正常同步后停止正常报文至超时守时，期间保持客户端运行。
    ...    操作：恢复比主机UTC快3610秒的时间源。
    ...    预期：至少两份新报文实际发出后仍保持超时守时，设备不跟随超出1小时限制的错误时间。
    [Tags]    id:sntp.tc10.unicast-3610    unicast    recovery
    mode=unicast    offset=3610

TC-10_单播_时间跳变转为断源超时后可接受快2秒的时间
    [Documentation]    操作1：当前时间源前移2秒，确认设备因时间跳变进入守时；随后停止报文，等待原因变为超时。
    ...    操作2：恢复比主机UTC快2秒的正常时间源，期间保持客户端运行。
    ...    预期：设备按断源后的1小时恢复规则重新同步，并实际跟随该时间源。
    [Tags]    id:sntp.tc10.unicast-reasontransition    unicast    recovery
    mode=unicast    path=reasonTransition

TC-10_广播_断源后接受慢3590秒的时间源
    [Documentation]    准备：正常同步后停止正常报文至超时守时，期间保持客户端运行。
    ...    操作：恢复比主机UTC慢3590秒的时间源。
    ...    预期：8秒内重新同步，告警正常，独立检查确认设备时钟跟随恢复后的参考。
    [Tags]    id:sntp.tc10.broadcast-negative-3590    broadcast    recovery
    mode=broadcast    offset=-3590

TC-10_广播_断源后接受快3590秒的时间源
    [Documentation]    准备：正常同步后停止正常报文至超时守时，期间保持客户端运行。
    ...    操作：恢复比主机UTC快3590秒的时间源。
    ...    预期：8秒内重新同步，告警正常，独立检查确认设备时钟跟随恢复后的参考。
    [Tags]    id:sntp.tc10.broadcast-3590    broadcast    recovery
    mode=broadcast    offset=3590

TC-10_广播_断源后拒绝慢3610秒的时间源
    [Documentation]    准备：正常同步后停止正常报文至超时守时，期间保持客户端运行。
    ...    操作：恢复比主机UTC慢3610秒的时间源。
    ...    预期：至少两份新报文实际发出后仍保持超时守时，设备不跟随超出1小时限制的错误时间。
    [Tags]    id:sntp.tc10.broadcast-negative-3610    broadcast    recovery
    mode=broadcast    offset=-3610

TC-10_广播_断源后拒绝快3610秒的时间源
    [Documentation]    准备：正常同步后停止正常报文至超时守时，期间保持客户端运行。
    ...    操作：恢复比主机UTC快3610秒的时间源。
    ...    预期：至少两份新报文实际发出后仍保持超时守时，设备不跟随超出1小时限制的错误时间。
    [Tags]    id:sntp.tc10.broadcast-3610    broadcast    recovery
    mode=broadcast    offset=3610

TC-10_广播_时间跳变转为断源超时后可接受快2秒的时间
    [Documentation]    操作1：当前时间源前移2秒，确认设备因时间跳变进入守时；随后停止报文，等待原因变为超时。
    ...    操作2：恢复比主机UTC快2秒的正常时间源，期间保持客户端运行。
    ...    预期：设备按断源后的1小时恢复规则重新同步，并实际跟随该时间源。
    [Tags]    id:sntp.tc10.broadcast-reasontransition    broadcast    recovery
    mode=broadcast    path=reasonTransition
