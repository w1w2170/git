"""验证报文与参考时钟；UDP 集成检查在本机回环地址和临时端口执行。"""

import socket
import threading
import time
import unittest
from datetime import datetime, timezone

from protocols.sntp.clock import ReferenceClock
from protocols.sntp.packet import (
    EMPTY_TIMESTAMP,
    NtpPacket,
    pack_timestamp,
    unpack_timestamp,
)
from protocols.sntp.server import PacketOptions, SntpSource


class PacketTests(unittest.TestCase):
    def test_known_wire_layout_and_signed_fields(self):
        raw_bytes = NtpPacket(
            mode=5,
            poll=-128,
            precision=-20,
            transmit=bytes.fromhex("0102030405060708"),
        ).encode()
        self.assertEqual(len(raw_bytes), 48)
        self.assertEqual(raw_bytes[:4], bytes((0x25, 1, 128, 236)))
        self.assertEqual(raw_bytes[12:16], b"TSSM")
        self.assertEqual(raw_bytes[40:48], bytes.fromhex("0102030405060708"))
        self.assertEqual(NtpPacket.decode(raw_bytes).poll, -128)

    def test_timestamp_era_rollover_and_zero_sentinel(self):
        boundary_utc = datetime(
            2036, 2, 7, 6, 28, 16, tzinfo=timezone.utc
        ).timestamp()
        for expected_utc in (
            boundary_utc - 0.5,
            boundary_utc + 0.5,
            boundary_utc + 86400 * 365 * 2,
        ):
            with self.subTest(expected_utc=expected_utc):
                encoded_timestamp = pack_timestamp(expected_utc)
                self.assertAlmostEqual(
                    unpack_timestamp(encoded_timestamp, expected_utc),
                    expected_utc,
                    places=6,
                )
        raw_timestamp = pack_timestamp(boundary_utc + 0.5)
        self.assertEqual(raw_timestamp[:4], bytes(4))
        self.assertNotEqual(raw_timestamp, EMPTY_TIMESTAMP)
        self.assertIsNone(unpack_timestamp(EMPTY_TIMESTAMP, boundary_utc))

    def test_mutation_preserves_requested_payload_lengths(self):
        for length in (0, 1, 47, 48, 49, 512, 513, 2048):
            with self.subTest(length=length):
                self.assertEqual(len(NtpPacket().encode(length)), length)
        with self.assertRaises(ValueError):
            NtpPacket.decode(bytes(47))

    def test_reference_clock_advances_without_changing_system_time(self):
        host_before = time.time()
        reference_clock = ReferenceClock()
        reference_clock.set_target(2085978496.25)
        first_time = reference_clock.now()
        time.sleep(0.02)
        self.assertGreater(reference_clock.now(), first_time)
        reference_clock.shift(7200)
        self.assertAlmostEqual(
            reference_clock.now() - first_time, 7200, delta=0.2
        )
        self.assertLess(abs(time.time() - host_before), 1)


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.source = SntpSource("127.0.0.1", 0, "127.0.0.1").start()
        self.addCleanup(self.source.stop)
        self.client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(self.client.close)
        self.client.bind(("127.0.0.1", 0))
        self.client.settimeout(1)

    def test_callbacks_do_not_hold_configuration_lock(self):
        """慢回调不能阻塞配置；取消后旧请求不能重新加入待发队列。"""
        for callback_kind in ("recorder", "request_handler"):
            with self.subTest(callback=callback_kind):
                entered = threading.Event()
                release = threading.Event()
                configured = threading.Event()

                def recorder(event):
                    if event["kind"] == "request":
                        entered.set()
                        release.wait(3)

                def handler(source, request, peer, received_utc, event):
                    entered.set()
                    release.wait(3)
                    source.reply(request, peer, request_id=event["sequence"])

                def configure():
                    self.source.configure(reply_enabled=False)
                    configured.set()

                self.source.recorder = (
                    recorder if callback_kind == "recorder" else None
                )
                self.source.configure(
                    request_handler=handler
                    if callback_kind == "request_handler"
                    else None
                )
                cursor = self.source.cursor()
                self.send_request()
                worker = threading.Thread(target=configure)
                try:
                    self.assertTrue(entered.wait(1), "未进入测试回调")
                    worker.start()
                    self.assertTrue(configured.wait(1), "回调阻塞了配置锁")
                finally:
                    release.set()
                    if worker.ident is not None:
                        worker.join(3)
                self.client.settimeout(0.1)
                with self.assertRaises(socket.timeout):
                    self.client.recvfrom(65535)
                self.assertFalse(self.source.events_since(cursor, "reply"))
                self.source.recorder = None

    def send_request(self):
        request_bytes = NtpPacket(
            mode=3, transmit=bytes.fromhex("ed123456789abcde")
        ).encode()
        self.client.sendto(request_bytes, ("127.0.0.1", self.source.port))
        return request_bytes

    def test_response_origin_is_byte_exact_and_timestamps_ordered(self):
        request_bytes = self.send_request()
        reply_bytes, peer = self.client.recvfrom(65535)
        reply_packet = NtpPacket.decode(reply_bytes)
        self.assertEqual(peer[1], self.source.port)
        self.assertEqual(reply_bytes[24:32], request_bytes[40:48])
        self.assertEqual(reply_packet.mode, 4)
        self.assertLessEqual(
            unpack_timestamp(reply_packet.receive),
            unpack_timestamp(reply_packet.transmit),
        )

    def test_delay_samples_transmit_at_actual_send_time(self):
        self.source.configure(PacketOptions(delay_seconds=0.15))
        self.send_request()
        reply_bytes, _ = self.client.recvfrom(65535)
        reply_packet = NtpPacket.decode(reply_bytes)
        self.assertGreaterEqual(
            unpack_timestamp(reply_packet.transmit)
            - unpack_timestamp(reply_packet.receive),
            0.14,
        )

    def test_old_reply_can_use_independent_clock_without_changing_source(self):
        old_clock = ReferenceClock(offset_seconds=0.5)

        def handler(source, raw, peer, received_utc, event):
            source.reply(
                raw,
                peer,
                received_utc + 0.5,
                PacketOptions(delay_seconds=0.05),
                event["sequence"],
                clock=old_clock,
            )

        self.source.configure(request_handler=handler)
        self.send_request()
        raw_reply, _ = self.client.recvfrom(65535)
        reply = NtpPacket.decode(raw_reply)
        transmit_utc = unpack_timestamp(reply.transmit)
        self.assertLess(abs(transmit_utc - old_clock.now()), 0.1)
        self.assertGreater(transmit_utc - self.source.clock.now(), 0.35)

    def test_silent_source_keeps_socket_and_records_requests(self):
        self.source.configure(reply_enabled=False)
        self.client.settimeout(0.1)
        self.send_request()
        with self.assertRaises(socket.timeout):
            self.client.recvfrom(65535)
        self.assertEqual(len(self.source.events_since(0, "request")), 1)
        self.source.configure()
        self.send_request()
        self.assertEqual(len(self.client.recvfrom(65535)[0]), 48)

    def test_request_sequence_can_drop_and_resume(self):
        request_indices = []

        def request_handler(
            source, request_bytes, peer, received_utc, event_data
        ):
            request_indices.append(event_data["request_index"])
            if len(request_indices) == 3:
                source.reply(request_bytes, peer, received_utc)

        self.source.configure(request_handler=request_handler)
        self.client.settimeout(0.05)
        for request_index in range(3):
            self.send_request()
            if request_index < 2:
                with self.assertRaises(socket.timeout):
                    self.client.recvfrom(65535)
            else:
                self.assertEqual(len(self.client.recvfrom(65535)[0]), 48)
        self.assertEqual(request_indices, [1, 2, 3])

    def test_malformed_and_duplicate_payloads_are_sent_verbatim(self):
        def request_handler(
            source, request_bytes, peer, received_utc, event_data
        ):
            source.reply(
                request_bytes,
                peer,
                received_utc,
                PacketOptions(
                    length=1, duplicates=1, duplicate_interval_seconds=0.02
                ),
                request_id=event_data["sequence"],
            )

        self.source.configure(request_handler=request_handler)
        self.send_request()
        first_reply = self.client.recvfrom(65535)[0]
        duplicate_reply = self.client.recvfrom(65535)[0]
        self.assertEqual(first_reply, duplicate_reply)
        self.assertEqual(len(first_reply), 1)
        deadline = time.monotonic() + 1
        while (
            not self.source.events_since(0, "duplicate")
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        request_id = self.source.events_since(0, "request")[0]["sequence"]
        reply_event = self.source.events_since(0, "reply")[0]
        duplicate_event = self.source.events_since(0, "duplicate")[0]
        self.assertEqual(
            (reply_event["request_id"], duplicate_event["request_id"]),
            (request_id, request_id),
        )
        self.assertEqual(reply_event["raw_hex"], duplicate_event["raw_hex"])

    def test_background_failure_propagates_and_socket_closes(self):
        self.source.configure(broadcast_enabled=True)
        deadline = time.monotonic() + 1
        while self.source.failure is None and time.monotonic() < deadline:
            time.sleep(0.01)
        with self.assertRaises(RuntimeError):
            self.source.raise_if_failed()
        with self.assertRaises(RuntimeError):
            self.source.stop()
        self.assertIsNone(self.source.socket_handle)
        self.source.failure = None
