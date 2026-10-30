*** Settings ***
Documentation    交换机对外应答与同步状态通告
...              测试电脑向交换机的SNTP服务端发送请求，检查应答、报文过滤及应答中声明的同步状态。
...              报文模式字段Mode=1为主动对等报文，Mode=3为客户端请求；设备分别应答Mode=2和Mode=4。
...              已同步时应答声明LI=0、层级1；首次同步前或超时守时时声明LI=3、层级0。
...              拒绝报文前后均检查合法请求可以应答，服务端报文校验规则按本产品预期验证。
...              仅对外应答场景先关闭校时；已同步场景先完成正常单播同步。各项均先确认来源网段与接口允许访问并验证合法请求。
...              正常应答须在2秒内返回48字节、版本4，Originate匹配本次请求，其他时间戳与设备时间一致。校时关闭或已同步状态下，两种请求模式的版本4正常应答由TC-12开关组合覆盖。
Resource         ../../resources/sntp.resource
Suite Setup      准备 SNTP 硬件套件
Suite Teardown   关闭 SNTP 硬件套件
Test Template    验证 SNTP 交换机对外应答
Test Tags        sntp    hardware    tc13

*** Test Cases ***
TC-13_首次同步前_应答版本4的客户端请求（Mode=3）
    [Documentation]    准备：使交换机处于尚未首次同步的初始状态，再开启对外应答。
    ...    操作：发送版本字段为4、模式字段为3的客户端请求。
    ...    预期：按套件规则返回合法时间应答。
    ...    同步声明：应答声明未同步（LI=3、层级0），不应误认为已获外部同步。
    [Tags]    id:sntp.tc13.init-valid-3-4    server    state:init    field:valid    accept
    state=init    kind=valid
    ...    mode=3    version=4

TC-13_仅开启对外应答_应答版本1的主动对等报文（Mode=1）
    [Documentation]    操作：发送版本字段为1、模式字段为1的主动对等报文。
    ...    预期：按套件规则返回合法时间应答。
    ...    同步声明：应答声明未同步（LI=3、层级0），不应误认为已获外部同步。
    [Tags]    id:sntp.tc13.server-valid-1-1    server    state:server    field:valid    accept
    state=server    kind=valid
    ...    mode=1    version=1

TC-13_仅开启对外应答_应答版本2的主动对等报文（Mode=1）
    [Documentation]    操作：发送版本字段为2、模式字段为1的主动对等报文。
    ...    预期：按套件规则返回合法时间应答。
    ...    同步声明：应答声明未同步（LI=3、层级0），不应误认为已获外部同步。
    [Tags]    id:sntp.tc13.server-valid-1-2    server    state:server    field:valid    accept
    state=server    kind=valid
    ...    mode=1    version=2

TC-13_仅开启对外应答_应答版本3的主动对等报文（Mode=1）
    [Documentation]    操作：发送版本字段为3、模式字段为1的主动对等报文。
    ...    预期：按套件规则返回合法时间应答。
    ...    同步声明：应答声明未同步（LI=3、层级0），不应误认为已获外部同步。
    [Tags]    id:sntp.tc13.server-valid-1-3    server    state:server    field:valid    accept
    state=server    kind=valid
    ...    mode=1    version=3

TC-13_仅开启对外应答_应答版本1的客户端请求（Mode=3）
    [Documentation]    操作：发送版本字段为1、模式字段为3的客户端请求。
    ...    预期：按套件规则返回合法时间应答。
    ...    同步声明：应答声明未同步（LI=3、层级0），不应误认为已获外部同步。
    [Tags]    id:sntp.tc13.server-valid-3-1    server    state:server    field:valid    accept
    state=server    kind=valid
    ...    mode=3    version=1

TC-13_仅开启对外应答_应答版本2的客户端请求（Mode=3）
    [Documentation]    操作：发送版本字段为2、模式字段为3的客户端请求。
    ...    预期：按套件规则返回合法时间应答。
    ...    同步声明：应答声明未同步（LI=3、层级0），不应误认为已获外部同步。
    [Tags]    id:sntp.tc13.server-valid-3-2    server    state:server    field:valid    accept
    state=server    kind=valid
    ...    mode=3    version=2

TC-13_仅开启对外应答_应答版本3的客户端请求（Mode=3）
    [Documentation]    操作：发送版本字段为3、模式字段为3的客户端请求。
    ...    预期：按套件规则返回合法时间应答。
    ...    同步声明：应答声明未同步（LI=3、层级0），不应误认为已获外部同步。
    [Tags]    id:sntp.tc13.server-valid-3-3    server    state:server    field:valid    accept
    state=server    kind=valid
    ...    mode=3    version=3

TC-13_仅开启对外应答_不应答Mode=0的报文
    [Documentation]    操作：发送Mode=0的报文。
    ...    预期：完整观察至少3秒，不收到应答；随后合法请求仍能得到应答。
    [Tags]    id:sntp.tc13.server-mode-0    server    state:server    field:mode    reject
    state=server    kind=mode    mode=0

TC-13_仅开启对外应答_不应答Mode=4的报文
    [Documentation]    操作：发送Mode=4的报文。
    ...    预期：完整观察至少3秒，不收到应答；随后合法请求仍能得到应答。
    [Tags]    id:sntp.tc13.server-mode-4    server    state:server    field:mode    reject
    state=server    kind=mode    mode=4

TC-13_仅开启对外应答_不应答版本字段为0的报文
    [Documentation]    操作：发送版本字段为0的报文。
    ...    预期：完整观察至少3秒，不收到应答；随后合法请求仍能得到应答。
    [Tags]    id:sntp.tc13.server-version-0    server    state:server    field:version    reject
    state=server    kind=version    version=0

TC-13_仅开启对外应答_不应答版本字段为5的报文
    [Documentation]    操作：发送版本字段为5的报文。
    ...    预期：完整观察至少3秒，不收到应答；随后合法请求仍能得到应答。
    [Tags]    id:sntp.tc13.server-version-5    server    state:server    field:version    reject
    state=server    kind=version    version=5

TC-13_仅开启对外应答_不应答47字节短报文
    [Documentation]    操作：发送47字节短报文。
    ...    预期：完整观察至少3秒，不收到应答；随后合法请求仍能得到应答。
    [Tags]    id:sntp.tc13.server-short-47    server    state:server    field:short    reject
    state=server    kind=short    length=47

TC-13_仅开启对外应答_产品标识校验开启时不应答缺少标识的请求
    [Documentation]    操作：保持交换机服务端产品标识校验，发送缺少产品标识的请求。
    ...    预期：完整观察至少3秒，不收到应答；随后合法请求仍能得到应答。
    [Tags]    id:sntp.tc13.server-tssm-on    server    state:server    field:tssm    reject
    state=server    kind=tssm    check=on

TC-13_仅开启对外应答_产品标识校验关闭时应答缺少标识的请求
    [Documentation]    操作：关闭交换机服务端产品标识校验，发送缺少产品标识的请求。
    ...    预期：2秒内正常应答，且修改服务端校验不改变客户端的产品标识校验开关。
    ...    同步声明：应答声明未同步（LI=3、层级0），不应误认为已获外部同步。
    [Tags]    id:sntp.tc13.server-tssm-off    server    state:server    field:tssm    accept
    state=server    kind=tssm    check=off

TC-13_已同步并开启对外应答_产品标识校验关闭时应答缺少标识的请求
    [Documentation]    操作：关闭交换机服务端产品标识校验，发送缺少产品标识的请求。
    ...    预期：2秒内正常应答，且修改服务端校验不改变客户端的产品标识校验开关。
    ...    同步声明：应答声明已同步（LI=0、层级1）。
    [Tags]    id:sntp.tc13.both-tssm-off    server    state:both    field:tssm    accept
    state=both    kind=tssm    check=off

TC-13_已同步并开启对外应答_断源超时后仍应答但声明未同步
    [Documentation]    操作：停止测试时间源，等待交换机从已同步变为超时守时，再发送合法请求。
    ...    预期：2秒内仍收到合法时间应答。
    ...    同步声明：应答声明未同步（LI=3、层级0），不应误认为已获外部同步。
    [Tags]    id:sntp.tc13.both-timeout-default    server    state:both    field:timeout    accept
    state=both    kind=timeout
