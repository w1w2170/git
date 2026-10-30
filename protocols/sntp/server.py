"""可控 UDP 时间源：单播、广播、延迟、重复及逐请求动作。"""

import heapq
import math
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from protocols.sntp.clock import ReferenceClock
from protocols.sntp.packet import EMPTY_TIMESTAMP, NtpPacket, pack_timestamp


@dataclass(frozen=True)
class PacketOptions:
    version: int = 4
    li: int = 0
    stratum: int = 1
    poll: int = 0
    mode: int | None = None
    tssm: bool = True
    zero_transmit: bool = False
    length: int = 48
    originate_mode: str = "echo"
    delay_seconds: float = 0
    duplicates: int = 0
    duplicate_interval_seconds: float = 0.1

    def __post_init__(self):
        NtpPacket(
            version=self.version,
            li=self.li,
            stratum=self.stratum,
            poll=self.poll,
            mode=4 if self.mode is None else self.mode,
        ).encode(self.length)
        if self.originate_mode not in ("echo", "zero", "mismatch"):
            raise ValueError("未知 Originate 注入方式。")
        if (
            not 0 <= self.delay_seconds <= 3600
            or not 0 <= self.duplicates <= 20
        ):
            raise ValueError("延迟或重复次数超出测试器范围。")
        if not 0.01 <= self.duplicate_interval_seconds <= 3600:
            raise ValueError("重复间隔必须为 0.01～3600 秒。")


@dataclass(order=True)
class ScheduledSend:
    """仅按截止时间和序号排序，其余字段描述实际发送任务。"""

    deadline: float
    sequence: int
    payload_factory: Callable = field(compare=False)
    peer: tuple = field(compare=False)
    kind: str = field(compare=False)
    request_id: int | str | None = field(compare=False)
    duplicate_options: PacketOptions | None = field(compare=False)
    generation: int = field(compare=False)


class SntpSource:
    def __init__(
        self,
        bind_ip,
        port=123,
        device_ip=None,
        broadcast_address=None,
        recorder=None,
        clock=None,
    ):
        self.bind_ip = bind_ip
        self.port = port
        self.device_ip = device_ip
        self.broadcast_address = broadcast_address
        self.recorder = recorder
        self.clock = clock or ReferenceClock()
        self.source_lock = threading.RLock()
        self.stop_event = threading.Event()
        self.events = deque(maxlen=20000)
        self.sequence = 0
        self.request_count = 0
        self.pending = []
        self.options = PacketOptions()
        self.request_handler = None
        self.reply_enabled = True
        self.broadcast_enabled = False
        self.broadcast_interval_seconds = 1
        self.next_broadcast = 0
        self.failure = None
        self.socket_handle = None
        self.worker = None
        self.generation = 0
        self.callback_context = threading.local()

    def start(self):
        socket_handle = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                socket_handle.setsockopt(
                    socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1
                )
            socket_handle.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            socket_handle.bind((self.bind_ip, self.port))
            socket_handle.settimeout(0.01)
        except BaseException:
            socket_handle.close()
            raise
        self.socket_handle = socket_handle
        self.port = socket_handle.getsockname()[1]
        self.stop_event.clear()
        self.worker = threading.Thread(
            target=self._run, name="SntpTestSource", daemon=True
        )
        try:
            self._record("ready", peer=[self.bind_ip, self.port])
            self.worker.start()
        except BaseException:
            socket_handle.close()
            self.socket_handle = None
            raise
        return self

    def _record(self, kind, **fields):
        with self.source_lock:
            event_data = self._new_event_locked(kind, **fields)
        self._publish_event(event_data)
        return event_data

    def _new_event_locked(self, kind, **fields):
        self.sequence += 1
        event_data = dict(
            sequence=self.sequence,
            kind=kind,
            monotonic=time.monotonic(),
            utc=time.time(),
            source=[self.bind_ip, self.port],
            **fields,
        )
        self.events.append(event_data)
        return event_data

    def _publish_event(self, event_data):
        # 外部回调在锁外执行；回调仍须及时返回，避免拖延工作线程的收发。
        if self.recorder:
            self.recorder(event_data)

    def cursor(self):
        with self.source_lock:
            return self.sequence

    def events_since(self, cursor=0, kind=None):
        self.raise_if_failed()
        with self.source_lock:
            return [
                event_data.copy()
                for event_data in self.events
                if event_data["sequence"] > cursor
                and (kind is None or event_data["kind"] == kind)
            ]

    def configure(
        self,
        options=None,
        reply_enabled=True,
        broadcast_enabled=False,
        interval_seconds=1,
        request_handler=None,
        cancel_pending=True,
        clock_shift_seconds=None,
    ):
        if not 0.01 <= interval_seconds <= 3600:
            raise ValueError("广播间隔必须为 0.01～3600 秒。")
        if clock_shift_seconds is not None and not math.isfinite(
            clock_shift_seconds
        ):
            raise ValueError("参考时间偏移必须为有限数。")
        with self.source_lock:
            # 与实际发送互斥，避免旧报文格式携带新参考时间。
            if clock_shift_seconds is not None:
                self.clock.shift(clock_shift_seconds)
            self.options = options or PacketOptions()
            self.reply_enabled = reply_enabled
            self.broadcast_enabled = broadcast_enabled
            self.broadcast_interval_seconds = interval_seconds
            self.request_handler = request_handler
            self.next_broadcast = time.monotonic()
            if cancel_pending:
                self.generation += 1
                self.pending.clear()
            # 新配置可立即发包，批次起点必须在释放发送锁之前取得。
            return self.sequence

    def schedule_raw(
        self,
        raw_packet,
        peer,
        delay_seconds=0,
        kind="injected",
        request_id=None,
    ):
        self._schedule(
            lambda: raw_packet, peer, delay_seconds, kind, request_id
        )

    def _schedule(
        self,
        payload_factory,
        peer,
        delay_seconds,
        kind,
        request_id,
        duplicate_options=None,
        generation=None,
    ):
        with self.source_lock:
            if generation is None:
                generation = getattr(
                    self.callback_context, "generation", self.generation
                )
            if generation != self.generation or self.stop_event.is_set():
                return
            event_data = self._new_event_locked(
                "scheduled", peer=list(peer), request_id=request_id
            )
            heapq.heappush(
                self.pending,
                ScheduledSend(
                    deadline=time.monotonic() + delay_seconds,
                    sequence=event_data["sequence"],
                    payload_factory=payload_factory,
                    peer=peer,
                    kind=kind,
                    request_id=request_id,
                    duplicate_options=duplicate_options,
                    generation=generation,
                ),
            )
        self._publish_event(event_data)

    def _packet(self, options, originate=None, received_utc=None, clock=None):
        if originate is not None:
            if options.originate_mode == "zero":
                originate = EMPTY_TIMESTAMP
            elif options.originate_mode == "mismatch":
                originate = bytes.fromhex("0102030405060708")
        return NtpPacket(
            version=options.version,
            mode=options.mode
            if options.mode is not None
            else (5 if originate is None else 4),
            li=options.li,
            stratum=options.stratum,
            poll=options.poll,
            reference_id=b"TSSM" if options.tssm else bytes(4),
            originate=EMPTY_TIMESTAMP if originate is None else originate,
            receive=EMPTY_TIMESTAMP
            if received_utc is None
            else pack_timestamp(received_utc),
            transmit=EMPTY_TIMESTAMP
            if options.zero_transmit
            else pack_timestamp((clock or self.clock).now()),
        ).encode(options.length)

    def reply(
        self,
        request_bytes,
        peer,
        received_utc=None,
        options=None,
        request_id=None,
        clock=None,
    ):
        options = options or self.options
        received_utc = (
            (clock or self.clock).now()
            if received_utc is None
            else received_utc
        )
        self._schedule(
            lambda: self._packet(
                options, request_bytes[40:48], received_utc, clock
            ),
            peer,
            options.delay_seconds,
            "reply",
            request_id,
            options,
        )

    def _send_locked(self, payload, peer, kind, request_id):
        self.socket_handle.sendto(payload, peer)
        return self._new_event_locked(
            kind,
            peer=list(peer),
            length=len(payload),
            raw_hex=payload.hex(),
            request_id=request_id,
        )

    def _handle_datagram(self, raw_packet, peer, received_utc):
        is_request = (
            len(raw_packet) >= 48
            and raw_packet[0] & 7 == 3
            and (self.device_ip is None or peer[0] == self.device_ip)
        )
        with self.source_lock:
            if is_request:
                self.request_count += 1
            event_data = self._new_event_locked(
                "request" if is_request else "received",
                peer=list(peer),
                length=len(raw_packet),
                raw_hex=raw_packet.hex(),
                request_index=self.request_count,
            )
            reply_enabled = self.reply_enabled
            handler = self.request_handler
            options = self.options
            generation = self.generation
        self._publish_event(event_data)
        if not is_request or not reply_enabled:
            return
        # 配置取消待发任务后，锁外旧回调不得重新加入旧请求。
        self.callback_context.generation = generation
        try:
            if handler:
                handler(self, raw_packet, peer, received_utc, event_data)
            else:
                self.reply(
                    raw_packet,
                    peer,
                    received_utc,
                    options,
                    request_id=event_data["sequence"],
                )
        finally:
            del self.callback_context.generation

    def _send_broadcast_if_due(self):
        with self.source_lock:
            now = time.monotonic()
            if (
                self.stop_event.is_set()
                or not self.broadcast_enabled
                or now < self.next_broadcast
            ):
                return
            if self.broadcast_address is None:
                raise ValueError("广播启用时必须提供实际广播地址。")
            event_data = self._send_locked(
                self._packet(self.options),
                (self.broadcast_address, 123),
                "broadcast",
                None,
            )
            self.next_broadcast = now + self.broadcast_interval_seconds
        self._publish_event(event_data)

    def _send_pending(self):
        while not self.stop_event.is_set():
            with self.source_lock:
                if (
                    not self.pending
                    or self.pending[0].deadline > time.monotonic()
                ):
                    return
                task = heapq.heappop(self.pending)
                payload = task.payload_factory()
                event_data = self._send_locked(
                    payload, task.peer, task.kind, task.request_id
                )
            self._publish_event(event_data)
            if task.kind == "reply" and task.duplicate_options:
                self._schedule_duplicates(task, payload)

    def _schedule_duplicates(self, task, payload):
        options = task.duplicate_options
        for index in range(options.duplicates):
            self._schedule(
                lambda: payload,
                task.peer,
                (index + 1) * options.duplicate_interval_seconds,
                "duplicate",
                task.request_id,
                generation=task.generation,
            )

    def _receive_once(self):
        try:
            raw_packet, peer = self.socket_handle.recvfrom(65535)
            received_utc = self.clock.now()
        except (socket.timeout, ConnectionResetError):
            return
        self._handle_datagram(raw_packet, peer, received_utc)

    def _run(self):
        try:
            while not self.stop_event.is_set():
                self._receive_once()
                self._send_broadcast_if_due()
                self._send_pending()
        except BaseException as error:
            self.failure = error
            self.stop_event.set()

    def raise_if_failed(self):
        if self.failure is not None:
            raise RuntimeError(
                f"SNTP 测试源后台失败：{self.failure}"
            ) from self.failure

    def stop(self):
        self.stop_event.set()
        with self.source_lock:
            self.generation += 1
            self.pending.clear()
        try:
            if self.worker:
                self.worker.join(timeout=2)
                if self.worker.is_alive():
                    raise RuntimeError("SNTP 测试源未在截止时间内停止。")
        finally:
            if self.socket_handle:
                self.socket_handle.close()
                self.socket_handle = None
        self.raise_if_failed()
