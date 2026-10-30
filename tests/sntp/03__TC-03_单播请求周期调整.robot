*** Settings ***
Documentation    单播请求周期调整
...              在交换机持续运行时依次设置1秒、5秒、1秒请求周期，检查实际请求间隔。
...              各阶段单独等待第一次请求，再测量稳定间隔，防止只改显示值或调大后无法调回。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Tags        sntp    hardware    tc03

*** Test Cases ***
TC-03_单播_请求周期从1秒改为5秒再改回1秒均生效
    [Documentation]    准备：交换机已按正常时间源完成单播同步。
    ...    操作：依次将请求周期设置为1秒、5秒、1秒；每阶段单独等待第一次请求，再采集六份稳定请求。
    ...    预期：每阶段的五个请求间隔符合对应周期范围；5秒阶段的间隔中位数比前后两个1秒阶段均增加超过2秒。
    ...    判定：首轮等待与稳定间隔分开检查，具体区间及中位数容差见用例规范。
    [Tags]    id:sntp.tc03.default    unicast
    验证 SNTP 请求周期调整
