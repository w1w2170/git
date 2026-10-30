*** Settings ***
Documentation    广播同步与来源过滤
...              交换机被动接收广播校时，正常工作时不应主动发送单播请求。
...              分别用错误发送方端口和第二个真实源地址检查过滤，再恢复原来源检查重新同步。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 广播来源过滤
Test Tags        sntp    hardware    tc05

*** Test Cases ***
TC-05_广播_持续校时且不主动发送单播请求
    [Documentation]    准备：完成正常广播同步。
    ...    操作：将当前测试时间源前移0.5秒，检查新广播仍可校时；再连续观察3秒。
    ...    预期：至少两份新广播实际发出且设备时钟跟随；观察期间请求计数不增加，测试时间源未收到单播请求。
    [Tags]    id:sntp.tc05.normal    unicast    broadcast
    source=normal

TC-05_广播_过滤错误发送方端口后可恢复同步
    [Documentation]    准备：完成正常广播同步，正常发送方端口为123。
    ...    操作：停止正常广播，改由源端口124发送比主机UTC快7200秒的时间；随后恢复原地址和端口的正常广播。
    ...    预期：本轮至少两份错误来源广播实际发送，来源、目标及错误时间正确；有效接收计数不增加，设备不跟随错误时间并进入超时守时；恢复原来源后至少两份正常新样本实际发送，状态重新同步且独立时钟跟随。
    [Tags]    id:sntp.tc05.wrongport    broadcast
    source=wrongPort

TC-05_广播_过滤错误发送方地址后可恢复同步
    [Documentation]    准备：完成正常广播同步，正常发送方端口为123。
    ...    操作：停止正常广播，改由第二个真实源地址的端口123发送比主机UTC快7200秒的时间；随后恢复原地址和端口的正常广播。
    ...    预期：本轮至少两份错误来源广播实际发送，来源、目标及错误时间正确；有效接收计数不增加，设备不跟随错误时间并进入超时守时；恢复原来源后至少两份正常新样本实际发送，状态重新同步且独立时钟跟随。
    [Tags]    id:sntp.tc05.wrongip    broadcast
    source=wrongIp
