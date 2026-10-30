"""根据设备接口地址确定服务端允许响应的来源网段。"""

import ipaddress
import re

from libraries.device.console import clean_console_text

SERVER_INTERFACES = {"eth1": "debug", "macvlan1": "mms", "macvlan2": "mms"}


def parse_ip_interfaces(output_text):
    """按 ifconfig 接口块读取 IPv4 和连续掩码，忽略 IPv6。"""
    interfaces = []
    current_interface = None
    for line_text in clean_console_text(output_text).splitlines():
        header = re.match(r"^([\w.-]+(?::\d+)?):?(?:\s|$)", line_text)
        if header:
            current_interface = header.group(1)
        address_match = re.search(r"\binet\s+(?:addr:\s*)?(\S+)", line_text)
        if not address_match:
            continue
        if current_interface is None:
            raise ValueError("IPv4 地址缺少所属接口块。")
        masks = re.findall(r"(?:\bMask:|\bnetmask\s+)\s*(\S+)", line_text)
        if len(masks) != 1:
            raise ValueError(
                f"接口 {current_interface} 的 IPv4 掩码缺失或重复。"
            )
        try:
            address = ipaddress.IPv4Address(address_match.group(1))
            mask_text = masks[0]
            mask = ipaddress.IPv4Address(
                int(mask_text, 16) if mask_text.startswith("0x") else mask_text
            )
            network = ipaddress.IPv4Network(f"{address}/{mask}", strict=False)
            if network.netmask != mask:
                raise ValueError("掩码不是连续的网络掩码。")
        except ValueError as error:
            raise ValueError(
                f"接口 {current_interface} 的 IPv4 地址或掩码无效：{error}"
            ) from error
        interfaces.append(
            dict(
                interface=current_interface,
                address=str(address),
                netmask=str(mask),
                network=str(network),
            )
        )
    return interfaces


def resolve_server_access(output_text, device_ip, source_ip):
    """目标按地址精确匹配，MMS 来源允许两个逻辑接口网段的并集。"""
    interfaces = parse_ip_interfaces(output_text)
    matches = [
        interface
        for interface in interfaces
        if interface["address"] == str(ipaddress.IPv4Address(device_ip))
    ]
    if len(matches) != 1:
        raise ValueError(
            f"设备地址 {device_ip} 必须唯一匹配接口，"
            f"实际匹配 {len(matches)} 项。"
        )
    target = matches[0]
    interface_type = SERVER_INTERFACES.get(target["interface"])
    if interface_type is None:
        raise ValueError(f"未适配的服务端接口：{target['interface']}。")
    allowed_interfaces = [
        interface
        for interface in interfaces
        if SERVER_INTERFACES.get(interface["interface"]) == interface_type
    ]
    source_address = ipaddress.IPv4Address(source_ip)
    allowed_networks = sorted(
        {interface["network"] for interface in allowed_interfaces}
    )
    if not any(
        source_address in ipaddress.IPv4Network(network)
        for network in allowed_networks
    ):
        raise ValueError(
            f"探针源地址 {source_ip} 不属于 {interface_type} 允许网段："
            + "、".join(allowed_networks)
        )
    return dict(
        target_interface=target,
        interface_type=interface_type,
        allowed_interfaces=allowed_interfaces,
        allowed_networks=allowed_networks,
        server_debug_port=interface_type == "debug",
    )
