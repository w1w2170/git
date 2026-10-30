*** Settings ***
Documentation    交换机校时与对外应答的独立开关
...              同一交换机具有两项独立功能：客户端向时间源校时，服务端向其他设备提供时间应答。
...              单播和广播各检查四种开关组合，避免把通信故障误当成关闭生效。
...              各项先完成对应模式同步并验证合法服务应答，再设置被测开关组合。
...              每项分别发送版本4、Mode=1和Mode=3请求：对外应答开启时2秒内返回48字节应答，版本4、Mode分别为2和4，Originate匹配本轮请求，时间戳符合设备时间。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 交换机校时与对外应答开关
Test Tags        sntp    hardware    tc12

*** Test Cases ***
TC-12_单播_校时与对外应答均关闭时不校时且不应答
    [Documentation]    校时检查：当前时间源前移7200秒，观察3秒；设备不发请求且不跟随错误时间。
    ...    预期：完整观察至少3秒，不收到交换机服务端应答。
    [Tags]    id:sntp.tc12.unicast-off    unicast    server
    mode=unicast    client=off    server=off

TC-12_单播_仅开启校时时能够同步且不对外应答
    [Documentation]    校时检查：当前时间源前移0.5秒，至少两份新报文实际发出后，检查仍已同步且设备时钟跟随。
    ...    预期：完整观察至少3秒，不收到交换机服务端应答。
    [Tags]    id:sntp.tc12.unicast-client    unicast    server
    mode=unicast    client=on    server=off

TC-12_单播_仅开启对外应答时停止校时并声明未同步
    [Documentation]    校时检查：当前时间源前移7200秒，观察3秒；设备不发请求且不跟随错误时间。
    ...    预期：收到有效应答，声明未同步（LI=3、层级0）。
    [Tags]    id:sntp.tc12.unicast-server    unicast    server
    mode=unicast    client=off    server=on

TC-12_单播_校时与对外应答同时开启时均正常
    [Documentation]    校时检查：当前时间源前移0.5秒，至少两份新报文实际发出后，检查仍已同步且设备时钟跟随。
    ...    预期：收到有效应答，声明已同步（LI=0、层级1）。
    [Tags]    id:sntp.tc12.unicast-both    unicast    server
    mode=unicast    client=on    server=on

TC-12_广播_校时与对外应答均关闭时不校时且不应答
    [Documentation]    校时检查：当前时间源前移7200秒，观察3秒；设备不发请求且不跟随错误时间。
    ...    预期：完整观察至少3秒，不收到交换机服务端应答。
    [Tags]    id:sntp.tc12.broadcast-off    broadcast    server
    mode=broadcast    client=off    server=off

TC-12_广播_仅开启校时时能够同步且不对外应答
    [Documentation]    校时检查：当前时间源前移0.5秒，至少两份新报文实际发出后，检查仍已同步且设备时钟跟随。
    ...    预期：完整观察至少3秒，不收到交换机服务端应答。
    [Tags]    id:sntp.tc12.broadcast-client    broadcast    server
    mode=broadcast    client=on    server=off

TC-12_广播_仅开启对外应答时停止校时并声明未同步
    [Documentation]    校时检查：当前时间源前移7200秒，观察3秒；设备不发请求且不跟随错误时间。
    ...    预期：收到有效应答，声明未同步（LI=3、层级0）。
    [Tags]    id:sntp.tc12.broadcast-server    broadcast    server
    mode=broadcast    client=off    server=on

TC-12_广播_校时与对外应答同时开启时均正常
    [Documentation]    校时检查：当前时间源前移0.5秒，至少两份新报文实际发出后，检查仍已同步且设备时钟跟随。
    ...    预期：收到有效应答，声明已同步（LI=0、层级1）。
    [Tags]    id:sntp.tc12.broadcast-both    broadcast    server
    mode=broadcast    client=on    server=on
