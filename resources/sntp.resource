*** Settings ***
Documentation    中科交换机SNTP校时与对外应答测试的共用入口。
...              先校验业务关键字、具名参数和稳定ID；未启用硬件时明确跳过。
...              目录与单文件入口共用准备和关闭操作，最先准备硬件的套件负责释放资源。
Library          libraries.sntp.library.SntpLibrary

*** Variables ***
${hardware_enabled}    ${False}
