*** Settings ***
Documentation    中科交换机SNTP校时与对外应答测试。
...              校时功能从测试时间源获取时间，对外应答功能向其他设备提供时间；两项功能均在同一交换机上。
...              现场参数由启动菜单或变量文件传入；先保存设备身份和原配置，再确认正常单播报文、同步状态和实际时钟。
...              各数据集独立执行和恢复；业务结果与清理结果分别记录，未覆盖项明确说明原因。
...              设备固定使用北京时间；UTC参考日期按UTC+8转换，测试不修改时区。
...              输入门限、观察限制与恢复要求见docs/cases/SNTP.md；证据文件见docs/architecture.md。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
