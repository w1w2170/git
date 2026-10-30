*** Settings ***
Documentation     直接使用 pySerial 验证软件回环，不连接真实交换机。
Suite Setup       初始化串口软件回环
Suite Teardown    Call Method    ${connection}    close
Test Setup        Call Method    ${connection}    reset_input_buffer
Test Timeout      10 seconds

*** Test Cases ***
串口软件回环应返回发送内容
    [Documentation]    操作：向pySerial的软件回环连接发送一段字节，再读取返回内容。
    ...    预期：返回字节与发送字节完全一致；本项只检查软件回环，不验证真实串口或交换机。
    [Tags]    smoke    id:smoke.serial.loopback
    ${payload}=    Evaluate    b"PING\\r\\n"
    Call Method    ${connection}    write    ${payload}
    ${response}=    Call Method    ${connection}    read_until
    Should Be Equal    ${response}    ${payload}

*** Keywords ***
初始化串口软件回环
    ${connection}=    Evaluate    serial.serial_for_url("loop://", timeout=1, write_timeout=1)    modules=serial
    Set Suite Variable    ${connection}
