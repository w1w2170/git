"""不访问设备的断言、时间窗口及服务端应答校验。"""

from protocols.sntp.packet import EMPTY_TIMESTAMP, NtpPacket, unpack_timestamp


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def check_clock_window(clock_data, before_utc, after_utc, tolerance_seconds):
    """设备时钟须落在查询窗口内并计入整秒截断。

    设备只显示整秒且向下截断，所以显示值最多比真实时钟慢 1 秒；
    上界不能额外放宽 1 秒，否则快 1 秒以上的设备也会被判通过。
    """
    require(
        before_utc - 1 - tolerance_seconds
        <= clock_data["utc_seconds"]
        <= after_utc + tolerance_seconds,
        "设备时钟未跟随当前测试时间源（已考虑整秒显示和查询窗口）。",
    )


def check_request_clock(request_event, source_offset):
    request_packet = NtpPacket.decode(bytes.fromhex(request_event["raw_hex"]))
    transmit_utc = unpack_timestamp(
        request_packet.transmit, request_event["utc"] + source_offset
    )
    require(
        transmit_utc is not None
        and abs(transmit_utc - request_event["utc"] - source_offset) < 0.1,
        "设备请求 T3 尚未跟随时间源，差异超过保守的 100 毫秒观察容差。",
    )


def check_reply_header(reply_packet, request_packet, expectations):
    require(
        reply_packet.version == expectations["server_reply_version"]
        and reply_packet.mode == (2 if request_packet.mode == 1 else 4),
        "服务端响应版本或模式不符。",
    )
    require(
        reply_packet.originate == request_packet.transmit,
        "交换机应答的请求回显时间戳（Originate）与本次请求不同。",
    )
    require(
        reply_packet.poll == expectations["server_reply_poll"]
        and reply_packet.precision == expectations["server_reply_precision"],
        "设备服务端的轮询指数（Poll）或精度字段（Precision）不符。",
    )


def check_reply_timestamps(reply_packet, device_clock_before, received_at):
    require(
        reply_packet.receive != EMPTY_TIMESTAMP
        and reply_packet.transmit != EMPTY_TIMESTAMP,
        "服务端时间戳无效。",
    )
    earliest_utc = device_clock_before["utc_seconds"] - 1
    latest_utc = (
        device_clock_before["utc_seconds"]
        + received_at
        - device_clock_before["monotonic"]
        + 2
    )
    receive_utc = unpack_timestamp(
        reply_packet.receive, device_clock_before["utc_seconds"]
    )
    transmit_utc = unpack_timestamp(
        reply_packet.transmit, device_clock_before["utc_seconds"]
    )
    require(
        earliest_utc <= receive_utc <= transmit_utc <= latest_utc,
        "服务端接收和发送时间戳不在设备查询与探针窗口内。",
    )
