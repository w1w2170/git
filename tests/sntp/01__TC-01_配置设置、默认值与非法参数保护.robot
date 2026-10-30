*** Settings ***
Documentation    配置设置、默认值与非法参数保护
...              检查设置值与设备查询结果一致，恢复默认命令有效，重复设置不产生额外作用。
...              非法命令逐项检查：先关闭两项功能并保存配置；执行后须返回可识别错误、配置不变且串口仍可查询。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 配置设置与非法参数保护
Test Tags        sntp    hardware    tc01

*** Test Cases ***
TC-01_配置生效、恢复默认值与重复设置
    [Documentation]    操作1：逐项设置模式、时间源地址、请求周期和校验开关，并查询设备确认。
    ...    操作2：执行恢复默认命令；重复设置周期、关闭功能，再重复启用已同步的校时功能。
    ...    预期：各项查询结果符合设置；请求周期恢复为默认60秒；关闭时不发请求，重复启用不重置同步或产生额外请求。
    ...    范围：默认服务器地址按型号预期核对；未登记型号仅使本项未覆盖。测试结束按原配置快照收尾。
    [Tags]    id:sntp.tc01.configuration    configuration
    action=configuration

TC-01_拒绝零秒请求周期且保持原配置
    [Documentation]    操作：执行命令“sntp client request-interval 0”；随后重新查询配置。
    [Tags]    id:sntp.tc01.interval-zero    configuration    reject
    action=invalid    command=sntp client request-interval 0

TC-01_拒绝超过上限的3601秒请求周期且保持原配置
    [Documentation]    操作：执行命令“sntp client request-interval 3601”；随后重新查询配置。
    [Tags]    id:sntp.tc01.interval-over-maximum    configuration    reject
    action=invalid    command=sntp client request-interval 3601

TC-01_拒绝负数请求周期且保持原配置
    [Documentation]    操作：执行命令“sntp client request-interval -1”；随后重新查询配置。
    [Tags]    id:sntp.tc01.interval-negative    configuration    reject
    action=invalid    command=sntp client request-interval -1

TC-01_拒绝小数请求周期且保持原配置
    [Documentation]    操作：执行命令“sntp client request-interval 1.5”；随后重新查询配置。
    [Tags]    id:sntp.tc01.interval-fraction    configuration    reject
    action=invalid    command=sntp client request-interval 1.5

TC-01_拒绝非数字请求周期且保持原配置
    [Documentation]    操作：执行命令“sntp client request-interval abc”；随后重新查询配置。
    [Tags]    id:sntp.tc01.interval-text    configuration    reject
    action=invalid    command=sntp client request-interval abc

TC-01_拒绝不支持的组播模式且保持原配置
    [Documentation]    操作：执行命令“sntp client mode multicast”；随后重新查询配置。
    [Tags]    id:sntp.tc01.unsupported-mode    configuration    reject
    action=invalid    command=sntp client mode multicast

TC-01_拒绝格式错误的服务器地址且保持原配置
    [Documentation]    操作：执行命令“sntp client server-ip 999.1.1.1”；随后重新查询配置。
    [Tags]    id:sntp.tc01.invalid-address    configuration    reject
    action=invalid    command=sntp client server-ip 999.1.1.1

TC-01_拒绝将设备自身地址设为时间源且保持原配置
    [Documentation]    操作：执行命令“sntp client server-ip {device_ip}”；设备自身地址取现场配置；随后重新查询配置。
    [Tags]    id:sntp.tc01.self-address    configuration    reject
    action=invalid    command=sntp client server-ip {device_ip}

TC-01_拒绝将全网广播地址255.255.255.255设为时间源且保持原配置
    [Documentation]    操作：执行命令“sntp client server-ip 255.255.255.255”；随后重新查询配置。
    [Tags]    id:sntp.tc01.broadcast-address    broadcast    configuration    reject
    action=invalid    command=sntp client server-ip 255.255.255.255

TC-01_拒绝客户端产品标识校验的非法开关值且保持原配置
    [Documentation]    操作：执行命令“sntp client tssm on”；随后重新查询配置。
    [Tags]    id:sntp.tc01.client-product-check    configuration    reject
    action=invalid    command=sntp client tssm on

TC-01_拒绝层级校验的非法开关值且保持原配置
    [Documentation]    操作：执行命令“sntp client stratum on”；随后重新查询配置。
    [Tags]    id:sntp.tc01.stratum-check    configuration    reject
    action=invalid    command=sntp client stratum on

TC-01_拒绝服务端产品标识校验的非法开关值且保持原配置
    [Documentation]    操作：执行命令“sntp server tssm on”；随后重新查询配置。
    [Tags]    id:sntp.tc01.server-product-check    configuration    reject
    action=invalid    command=sntp server tssm on

TC-01_拒绝缺少参数的请求周期命令且保持原配置
    [Documentation]    操作：执行命令“sntp client request-interval”；随后重新查询配置。
    [Tags]    id:sntp.tc01.missing-argument    configuration    reject
    action=invalid    command=sntp client request-interval

TC-01_拒绝含多余参数的请求周期命令且保持原配置
    [Documentation]    操作：执行命令“sntp client request-interval 1 extra”；随后重新查询配置。
    [Tags]    id:sntp.tc01.extra-argument    configuration    reject
    action=invalid    command=sntp client request-interval 1 extra

TC-01_拒绝300字符的超长服务器地址且保持原配置
    [Documentation]    操作：执行命令“sntp client server-ip {longArgument}”；超长参数替换为300个A字符；随后重新查询配置。
    [Tags]    id:sntp.tc01.long-address    configuration    reject
    action=invalid    command=sntp client server-ip {longArgument}
