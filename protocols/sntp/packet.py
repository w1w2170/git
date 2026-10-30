"""NTP 固定头及原始时间戳；允许测试器有意构造无效报文。"""

import math
import struct
import time
from dataclasses import dataclass

NTP_EPOCH_SECONDS = 2208988800
TIMESTAMP_SCALE = 1 << 32
HEADER_STRUCT = struct.Struct("!BBbbII4s8s8s8s8s")
EMPTY_TIMESTAMP = bytes(8)


def pack_timestamp(unix_seconds):
    """保留小数并按 32 位秒字段编码，支持 2036 年跨 Era。"""
    if not math.isfinite(unix_seconds):
        raise ValueError("时间戳必须是有限数。")
    ntp_seconds = unix_seconds + NTP_EPOCH_SECONDS
    whole_seconds = math.floor(ntp_seconds)
    fraction = int((ntp_seconds - whole_seconds) * TIMESTAMP_SCALE)
    return struct.pack("!II", whole_seconds % TIMESTAMP_SCALE, fraction)


def unpack_timestamp(raw_timestamp, reference_unix=None):
    """根据附近的参考日期推断 Era；全零哨兵返回 None。"""
    if len(raw_timestamp) != 8:
        raise ValueError("NTP 时间戳必须是 8 字节。")
    if raw_timestamp == EMPTY_TIMESTAMP:
        return None
    seconds, fraction = struct.unpack("!II", raw_timestamp)
    reference_ntp = (
        time.time() if reference_unix is None else reference_unix
    ) + NTP_EPOCH_SECONDS
    era_number = round((reference_ntp - seconds) / TIMESTAMP_SCALE)
    return (
        seconds
        + era_number * TIMESTAMP_SCALE
        + fraction / TIMESTAMP_SCALE
        - NTP_EPOCH_SECONDS
    )


@dataclass(frozen=True)
class NtpPacket:
    version: int = 4
    mode: int = 4
    li: int = 0
    stratum: int = 1
    poll: int = 0
    precision: int = -20
    reference_id: bytes = b"TSSM"
    reference: bytes = EMPTY_TIMESTAMP
    originate: bytes = EMPTY_TIMESTAMP
    receive: bytes = EMPTY_TIMESTAMP
    transmit: bytes = EMPTY_TIMESTAMP
    root_delay: int = 0
    root_dispersion: int = 0

    def encode(self, length=48):
        if type(length) is not int or not 0 <= length <= 65507:
            raise ValueError("UDP 负载长度必须是 0～65507 的整数。")
        if (
            not 0 <= self.version <= 7
            or not 0 <= self.mode <= 7
            or not 0 <= self.li <= 3
        ):
            raise ValueError("Version、Mode 或 LI 超出位宽。")
        if len(self.reference_id) != 4 or any(
            len(value) != 8
            for value in (
                self.reference,
                self.originate,
                self.receive,
                self.transmit,
            )
        ):
            raise ValueError(
                "Reference ID 必须为 4 字节，各时间戳必须为 8 字节。"
            )
        header_bytes = HEADER_STRUCT.pack(
            self.li << 6 | self.version << 3 | self.mode,
            self.stratum,
            self.poll,
            self.precision,
            self.root_delay,
            self.root_dispersion,
            self.reference_id,
            self.reference,
            self.originate,
            self.receive,
            self.transmit,
        )
        return header_bytes[:length].ljust(length, b"\0")

    @classmethod
    def decode(cls, raw_packet):
        if len(raw_packet) < HEADER_STRUCT.size:
            raise ValueError(f"报文短于 48 字节：{len(raw_packet)}。")
        values = HEADER_STRUCT.unpack_from(raw_packet)
        return cls(
            version=(values[0] >> 3) & 7,
            mode=values[0] & 7,
            li=values[0] >> 6,
            stratum=values[1],
            poll=values[2],
            precision=values[3],
            root_delay=values[4],
            root_dispersion=values[5],
            reference_id=values[6],
            reference=values[7],
            originate=values[8],
            receive=values[9],
            transmit=values[10],
        )
