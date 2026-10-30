*** Settings ***
Documentation    单播无应答检测与同步恢复
...              分别检查已同步后停止应答、成功应答打断连续失败，以及从未同步时无应答。
...              守时表示暂不采用外部时间校时、由本地时钟继续走时；失败轮次按实际请求记录确认。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 单播无应答检测与恢复
Test Tags        sntp    hardware    tc04

*** Test Cases ***
TC-04_单播_连续三轮无应答后守时并可恢复校时
    [Documentation]    准备：完成单播同步，再用一次正常应答让连续失败计数重新开始。
    ...    操作：对后续实际请求停止应答，等待第三轮接收等待结束，再恢复比原时间源快0.5秒的正常应答。
    ...    预期：18秒上限内进入超时守时，使用本地时钟且告警为Y/Y/N；恢复应答后重新同步并实际校正时间。
    ...    判定：逐轮请求间隔和第三轮等待下限按用例规范检查，不能只凭等待时长推定失败轮数。
    [Tags]    id:sntp.tc04.timeout    unicast    recovery
    path=timeout

TC-04_单播_一次成功应答打断连续失败计数
    [Documentation]    准备：完成正常单播同步。
    ...    操作：按实际请求依次安排两轮无应答、一次成功应答、两轮无应答和再次成功应答。
    ...    预期：观察期间保持已同步；成功应答前后的两组失败不能累计成连续三轮失败。
    [Tags]    id:sntp.tc04.retryreset    unicast    recovery
    path=retryReset

TC-04_单播_首次同步前无应答后仍可接受快两小时的时间源
    [Documentation]    准备：交换机尚未完成首次同步，测试时间源不应答。
    ...    操作：确认三轮请求并继续观察3.2秒，再恢复比主机UTC快两小时（7200秒）的时间源。
    ...    预期：无应答期间保持初始状态；恢复后完成首次校时，显示已同步且时钟跟随时间源。
    [Tags]    id:sntp.tc04.init    unicast    recovery
    path=init
