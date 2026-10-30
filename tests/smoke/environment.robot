*** Settings ***
Documentation     验证当前解释器能导入基础依赖，不连接设备。
Library           Process
Test Timeout      20 seconds

*** Test Cases ***
当前解释器应能导入基础依赖
    [Documentation]    操作：使用当前Python解释器启动辅助进程，导入Robot和pySerial。
    ...    预期：退出码为0，输出IMPORT_OK且没有错误输出；不连接交换机。
    [Tags]    smoke    id:smoke.environment.imports
    ${pythonExecutable}=    Evaluate    sys.executable    modules=sys
    ${result}=    Run Process    ${pythonExecutable}    -X    utf8    -c
    ...    import robot, serial; print('IMPORT_OK')
    ...    cwd=${EXECDIR}    output_encoding=UTF-8    timeout=10 seconds    on_timeout=kill
    Should Be Equal As Integers    ${result.rc}    0
    Should Be Equal    ${result.stdout}    IMPORT_OK
    Should Be Empty    ${result.stderr}
