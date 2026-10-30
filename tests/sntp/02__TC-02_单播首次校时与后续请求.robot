*** Settings ***
Documentation    单播首次校时与后续请求
...              交换机主动向测试时间源请求时间，检查首次校时和正常请求报文。
...              首次校时分别使用与主机UTC一致、快两小时和慢两小时的参考时间。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 单播首次校时
Test Tags        sntp    hardware    tc02

*** Test Cases ***
TC-02_单播_正常时间首次校时后继续发送有效请求
    [Documentation]    准备：以主机UTC作为参考，重新启用交换机单播校时功能。
    ...    操作：测试时间源与主机UTC一致。
    ...    预期：同步后至少两份新应答实际发出，设备显示已同步，独立核对设备时钟已跟随参考时间。
    ...    后续检查：再捕获三轮请求，版本字段为4、模式字段为3，发送时间戳非零且时钟仍跟随参考。
    [Tags]    baseline    id:sntp.tc02.0    unicast
    offset=0

TC-02_单播_首次校时接受快两小时的时间源
    [Documentation]    准备：以主机UTC作为参考，重新启用交换机单播校时功能。
    ...    操作：测试时间源比主机UTC快两小时（7200秒）。
    ...    预期：同步后至少两份新应答实际发出，设备显示已同步，独立核对设备时钟已跟随参考时间。
    [Tags]    id:sntp.tc02.7200    unicast
    offset=7200

TC-02_单播_首次校时接受慢两小时的时间源
    [Documentation]    准备：以主机UTC作为参考，重新启用交换机单播校时功能。
    ...    操作：测试时间源比主机UTC慢两小时（7200秒）。
    ...    预期：同步后至少两份新应答实际发出，设备显示已同步，独立核对设备时钟已跟随参考时间。
    [Tags]    id:sntp.tc02.negative-7200    unicast
    offset=-7200
