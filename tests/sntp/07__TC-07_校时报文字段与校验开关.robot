*** Settings ***
Documentation    校时报文字段与校验开关
...              分别改变校时报文的长度、版本、时间戳、产品标识、同步指示和层级值，检查校时结果。
...              交换机的单播／广播运行模式与报文模式字段（Mode）分别描述；LI=3表示时间源声明未同步。
...              空包及错误Mode只约束本项列出的外部行为。
...              告警按HostTPortAlm、HostTSrvAlm、HostContAlm顺序列出，Y表示触发，N表示未触发；详细门限见用例规范。
...              各项先建立对应运行模式的正常同步基线。
...              接受项至少两份本轮报文实际发出，状态为已同步、时间源为sntp、告警N/N/N，并独立核对实际时钟。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 校时报文字段与校验开关
Test Tags        sntp    hardware    tc07

*** Test Cases ***
TC-07_单播_空UDP报文不引起异常跳时
    [Documentation]    操作：改为发送不含任何数据的UDP报文，观察3秒，确认本轮至少一份零字节报文实际发送。
    ...    预期：设备时间仍在主机UTC附近自然推进，不发生异常跳变。
    ...    范围：空报文没有时间戳，本项不规定设备必须报告哪种异常状态。
    [Tags]    id:sntp.tc07.unicast-length-0-on    unicast    observe    field:length    check:on
    mode=unicast    field=length
    ...    value=0    check=on

TC-07_单播_拒绝47字节报文
    [Documentation]    操作：将当前时间源前移7200秒，发送47字节报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.unicast-length-47-on    unicast    reject    field:length    check:on
    mode=unicast    field=length
    ...    value=47    check=on

TC-07_单播_接受49字节报文
    [Documentation]    操作：将当前时间源前移0.5秒，发送49字节报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.unicast-length-49-on    unicast    accept    field:length    check:on
    mode=unicast    field=length
    ...    value=49    check=on

TC-07_单播_接受512字节校时且不采纳513字节超长报文
    [Documentation]    对照：当前时间源前移0.5秒，以512字节正常报文确认设备能够实际校时。
    ...    操作：在该时间源上再前移0.5秒，发送513字节超长报文。
    ...    预期：至少三份超长报文实际发出，独立测时确认设备未采纳新增的0.5秒偏移。
    ...    业务恢复：改回正常报文，确认新样本使设备重新同步且实际跟随时间源。
    ...    范围：513字节阶段只约束时钟结果，不规定必须出现时间源异常状态；512／513字节是本产品回归边界。
    [Tags]    id:sntp.tc07.unicast-length-513-on    unicast    observe    field:length    check:on
    mode=unicast    field=length
    ...    value=513    check=on

TC-07_单播_拒绝版本字段为0的报文
    [Documentation]    操作：将当前时间源前移7200秒，发送版本字段为0的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为N/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.unicast-version-0-on    unicast    reject    field:version    check:on
    mode=unicast    field=version
    ...    value=0    check=on

TC-07_单播_接受版本字段为1的报文
    [Documentation]    操作：将当前时间源前移0.5秒，发送版本字段为1的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.unicast-version-1-on    unicast    accept    field:version    check:on
    mode=unicast    field=version
    ...    value=1    check=on

TC-07_单播_接受版本字段为2的报文
    [Documentation]    操作：将当前时间源前移0.5秒，发送版本字段为2的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.unicast-version-2-on    unicast    accept    field:version    check:on
    mode=unicast    field=version
    ...    value=2    check=on

TC-07_单播_接受版本字段为3的报文
    [Documentation]    操作：将当前时间源前移0.5秒，发送版本字段为3的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.unicast-version-3-on    unicast    accept    field:version    check:on
    mode=unicast    field=version
    ...    value=3    check=on

TC-07_单播_拒绝版本字段为5的报文
    [Documentation]    操作：将当前时间源前移7200秒，发送版本字段为5的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为N/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.unicast-version-5-on    unicast    reject    field:version    check:on
    mode=unicast    field=version
    ...    value=5    check=on

TC-07_单播_拒绝发送时间戳全零的报文
    [Documentation]    操作：将当前时间源前移7200秒，发送T3（发送时间戳）全零的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    ...    附加检查：发送时间戳错误计数增加。
    [Tags]    id:sntp.tc07.unicast-zero-transmit-1-on    unicast    reject    field:zero-transmit    check:on
    mode=unicast    field=zero_transmit
    ...    value=1    check=on

TC-07_单播_产品标识校验开启时拒绝缺少产品标识的报文
    [Documentation]    设置：保持产品标识校验开启。
    ...    操作：将当前时间源前移7200秒，发送缺少产品标识的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.unicast-tssm-0-on    unicast    reject    field:tssm    check:on
    mode=unicast    field=tssm
    ...    value=0    check=on

TC-07_单播_产品标识校验关闭时接受缺少产品标识的报文
    [Documentation]    设置：关闭产品标识校验。
    ...    操作：将当前时间源前移0.5秒，发送缺少产品标识的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.unicast-tssm-0-off    unicast    accept    field:tssm    check:off
    mode=unicast    field=tssm
    ...    value=0    check=off

TC-07_单播_层级校验开启时拒绝声明时间源未同步（LI=3）的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移7200秒，发送声明时间源未同步（LI=3）的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为N/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.unicast-li-3-on    unicast    reject    field:li    check:on
    mode=unicast    field=li
    ...    value=3    check=on

TC-07_单播_层级校验关闭时接受声明时间源未同步（LI=3）的报文
    [Documentation]    设置：关闭层级校验。
    ...    操作：将当前时间源前移0.5秒，发送声明时间源未同步（LI=3）的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.unicast-li-3-off    unicast    accept    field:li    check:off
    mode=unicast    field=li
    ...    value=3    check=off

TC-07_单播_层级校验开启时拒绝时间源层级值为0的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移7200秒，发送时间源层级值为0的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.unicast-stratum-0-on    unicast    reject    field:stratum    check:on
    mode=unicast    field=stratum
    ...    value=0    check=on

TC-07_单播_层级校验关闭时接受时间源层级值为0的报文
    [Documentation]    设置：关闭层级校验。
    ...    操作：将当前时间源前移0.5秒，发送时间源层级值为0的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.unicast-stratum-0-off    unicast    accept    field:stratum    check:off
    mode=unicast    field=stratum
    ...    value=0    check=off

TC-07_单播_层级校验开启时接受时间源层级值为15的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移0.5秒，发送时间源层级值为15的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.unicast-stratum-15-on    unicast    accept    field:stratum    check:on
    mode=unicast    field=stratum
    ...    value=15    check=on

TC-07_单播_层级校验开启时拒绝时间源层级值为16的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移7200秒，发送时间源层级值为16的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.unicast-stratum-16-on    unicast    reject    field:stratum    check:on
    mode=unicast    field=stratum
    ...    value=16    check=on

TC-07_单播_层级校验关闭时接受时间源层级值为16的报文
    [Documentation]    设置：关闭层级校验。
    ...    操作：将当前时间源前移0.5秒，发送时间源层级值为16的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.unicast-stratum-16-off    unicast    accept    field:stratum    check:off
    mode=unicast    field=stratum
    ...    value=16    check=off

TC-07_单播_层级校验开启时拒绝时间源层级值为255的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移7200秒，发送时间源层级值为255的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.unicast-stratum-255-on    unicast    reject    field:stratum    check:on
    mode=unicast    field=stratum
    ...    value=255    check=on

TC-07_广播_空UDP报文不引起异常跳时
    [Documentation]    操作：改为发送不含任何数据的UDP报文，观察3秒，确认本轮至少一份零字节报文实际发送。
    ...    预期：设备时间仍在主机UTC附近自然推进，不发生异常跳变。
    ...    范围：空报文没有时间戳，本项不规定设备必须报告哪种异常状态。
    [Tags]    id:sntp.tc07.broadcast-length-0-on    broadcast    observe    field:length    check:on
    mode=broadcast    field=length
    ...    value=0    check=on

TC-07_广播_拒绝47字节报文
    [Documentation]    操作：将当前时间源前移7200秒，发送47字节报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.broadcast-length-47-on    broadcast    reject    field:length    check:on
    mode=broadcast    field=length
    ...    value=47    check=on

TC-07_广播_接受49字节报文
    [Documentation]    操作：将当前时间源前移0.5秒，发送49字节报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.broadcast-length-49-on    broadcast    accept    field:length    check:on
    mode=broadcast    field=length
    ...    value=49    check=on

TC-07_广播_接受512字节校时且不采纳513字节超长报文
    [Documentation]    对照：当前时间源前移0.5秒，以512字节正常报文确认设备能够实际校时。
    ...    操作：在该时间源上再前移0.5秒，发送513字节超长报文。
    ...    预期：至少三份超长报文实际发出，独立测时确认设备未采纳新增的0.5秒偏移。
    ...    业务恢复：改回正常报文，确认新样本使设备重新同步且实际跟随时间源。
    ...    范围：513字节阶段只约束时钟结果，不规定必须出现时间源异常状态；512／513字节是本产品回归边界。
    [Tags]    id:sntp.tc07.broadcast-length-513-on    broadcast    observe    field:length    check:on
    mode=broadcast    field=length
    ...    value=513    check=on

TC-07_广播_拒绝版本字段为0的报文
    [Documentation]    操作：将当前时间源前移7200秒，发送版本字段为0的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为N/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.broadcast-version-0-on    broadcast    reject    field:version    check:on
    mode=broadcast    field=version
    ...    value=0    check=on

TC-07_广播_接受版本字段为1的报文
    [Documentation]    操作：将当前时间源前移0.5秒，发送版本字段为1的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.broadcast-version-1-on    broadcast    accept    field:version    check:on
    mode=broadcast    field=version
    ...    value=1    check=on

TC-07_广播_接受版本字段为2的报文
    [Documentation]    操作：将当前时间源前移0.5秒，发送版本字段为2的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.broadcast-version-2-on    broadcast    accept    field:version    check:on
    mode=broadcast    field=version
    ...    value=2    check=on

TC-07_广播_接受版本字段为3的报文
    [Documentation]    操作：将当前时间源前移0.5秒，发送版本字段为3的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.broadcast-version-3-on    broadcast    accept    field:version    check:on
    mode=broadcast    field=version
    ...    value=3    check=on

TC-07_广播_拒绝版本字段为5的报文
    [Documentation]    操作：将当前时间源前移7200秒，发送版本字段为5的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为N/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.broadcast-version-5-on    broadcast    reject    field:version    check:on
    mode=broadcast    field=version
    ...    value=5    check=on

TC-07_广播_拒绝发送时间戳全零的报文
    [Documentation]    操作：将当前时间源前移7200秒，发送T3（发送时间戳）全零的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    ...    附加检查：发送时间戳错误计数增加。
    [Tags]    id:sntp.tc07.broadcast-zero-transmit-1-on    broadcast    reject    field:zero-transmit    check:on
    mode=broadcast    field=zero_transmit
    ...    value=1    check=on

TC-07_广播_产品标识校验开启时拒绝缺少产品标识的报文
    [Documentation]    设置：保持产品标识校验开启。
    ...    操作：将当前时间源前移7200秒，发送缺少产品标识的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.broadcast-tssm-0-on    broadcast    reject    field:tssm    check:on
    mode=broadcast    field=tssm
    ...    value=0    check=on

TC-07_广播_产品标识校验关闭时接受缺少产品标识的报文
    [Documentation]    设置：关闭产品标识校验。
    ...    操作：将当前时间源前移0.5秒，发送缺少产品标识的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.broadcast-tssm-0-off    broadcast    accept    field:tssm    check:off
    mode=broadcast    field=tssm
    ...    value=0    check=off

TC-07_广播_层级校验开启时拒绝声明时间源未同步（LI=3）的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移7200秒，发送声明时间源未同步（LI=3）的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为N/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.broadcast-li-3-on    broadcast    reject    field:li    check:on
    mode=broadcast    field=li
    ...    value=3    check=on

TC-07_广播_层级校验关闭时接受声明时间源未同步（LI=3）的报文
    [Documentation]    设置：关闭层级校验。
    ...    操作：将当前时间源前移0.5秒，发送声明时间源未同步（LI=3）的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.broadcast-li-3-off    broadcast    accept    field:li    check:off
    mode=broadcast    field=li
    ...    value=3    check=off

TC-07_广播_层级校验开启时拒绝时间源层级值为0的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移7200秒，发送时间源层级值为0的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.broadcast-stratum-0-on    broadcast    reject    field:stratum    check:on
    mode=broadcast    field=stratum
    ...    value=0    check=on

TC-07_广播_层级校验关闭时接受时间源层级值为0的报文
    [Documentation]    设置：关闭层级校验。
    ...    操作：将当前时间源前移0.5秒，发送时间源层级值为0的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.broadcast-stratum-0-off    broadcast    accept    field:stratum    check:off
    mode=broadcast    field=stratum
    ...    value=0    check=off

TC-07_广播_层级校验开启时接受时间源层级值为15的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移0.5秒，发送时间源层级值为15的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.broadcast-stratum-15-on    broadcast    accept    field:stratum    check:on
    mode=broadcast    field=stratum
    ...    value=15    check=on

TC-07_广播_层级校验开启时拒绝时间源层级值为16的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移7200秒，发送时间源层级值为16的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.broadcast-stratum-16-on    broadcast    reject    field:stratum    check:on
    mode=broadcast    field=stratum
    ...    value=16    check=on

TC-07_广播_层级校验关闭时接受时间源层级值为16的报文
    [Documentation]    设置：关闭层级校验。
    ...    操作：将当前时间源前移0.5秒，发送时间源层级值为16的报文。
    ...    预期：采纳本轮偏移，满足套件的正常校时检查。
    [Tags]    id:sntp.tc07.broadcast-stratum-16-off    broadcast    accept    field:stratum    check:off
    mode=broadcast    field=stratum
    ...    value=16    check=off

TC-07_广播_层级校验开启时拒绝时间源层级值为255的报文
    [Documentation]    设置：保持层级校验开启。
    ...    操作：将当前时间源前移7200秒，发送时间源层级值为255的报文。
    ...    预期：2秒内报告时间源异常和未同步操作状态，首次告警为Y/Y/N，设备不跟随错误时间。
    [Tags]    id:sntp.tc07.broadcast-stratum-255-on    broadcast    reject    field:stratum    check:on
    mode=broadcast    field=stratum
    ...    value=255    check=on

TC-07_广播_忽略Mode=3报文中的错误时间
    [Documentation]    操作：将当前时间源前移7200秒，发送Mode=3的报文，观察3秒。
    ...    预期：设备不跟随错误时间，有效客户端接收计数不增加。
    ...    范围：Mode是报文字段，本项只约束外部时钟和有效接收计数，不规定特定守时原因。
    [Tags]    id:sntp.tc07.broadcast-mode-3-on    broadcast    observe    field:mode    check:on
    mode=broadcast    field=mode
    ...    value=3    check=on

TC-07_广播_忽略Mode=4报文中的错误时间
    [Documentation]    操作：将当前时间源前移7200秒，发送Mode=4的报文，观察3秒。
    ...    预期：设备不跟随错误时间，有效客户端接收计数不增加。
    ...    范围：Mode是报文字段，本项只约束外部时钟和有效接收计数，不规定特定守时原因。
    [Tags]    id:sntp.tc07.broadcast-mode-4-on    broadcast    observe    field:mode    check:on
    mode=broadcast    field=mode
    ...    value=4    check=on
