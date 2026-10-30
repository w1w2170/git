"""场景离线检查的假时钟、事件时间线和可控故障源；不创建真实外设。"""

from unittest.mock import Mock, patch

from libraries.sntp.scenarios import ScenarioRig
from protocols.sntp.clock import ReferenceClock
from protocols.sntp.packet import NtpPacket, pack_timestamp
from protocols.sntp.server import SntpSource


class FakeClock:
    def __init__(self, monotonic_seconds=10, advance_utc=True):
        self.monotonic_seconds = monotonic_seconds
        self.anchor_monotonic = monotonic_seconds
        self.anchor_utc = 1700000000
        self.advance_utc = advance_utc

    def monotonic(self):
        return self.monotonic_seconds

    def time(self):
        elapsed = self.monotonic_seconds - self.anchor_monotonic
        return self.anchor_utc + (elapsed if self.advance_utc else 0)

    def sleep(self, duration_seconds):
        self.monotonic_seconds += duration_seconds

    def install(self, test_case, *modules):
        """替换模块引用，不修改其他模块共享的标准库 time 对象。"""
        modules = list(modules)
        if "libraries.sntp.rig" in modules:
            modules.append("libraries.sntp.clock_observer")
        for module in modules:
            time_patch = patch(module + ".time", self)
            time_patch.start()
            test_case.addCleanup(time_patch.stop)


class EventTimeline:
    def __init__(self, clock):
        self.clock = clock
        self.events = []

    def events_since(self, cursor=0, kind=None):
        return [
            event
            for event in self.events
            if event["sequence"] > cursor
            and event["monotonic"] <= self.clock.monotonic()
            and (kind is None or event["kind"] == kind)
        ]

    def cursor(self):
        return max([10] + [event["sequence"] for event in self.events_since()])


def scenario_rig(output_directory, timeline):
    rig = ScenarioRig(
        dict(broadcast_address="192.168.2.255"), output_directory
    )
    rig.source = Mock(spec=SntpSource)
    rig.source.clock = Mock(wraps=ReferenceClock(time_source=timeline.clock))
    rig.source.events_since.side_effect = timeline.events_since
    rig.source.cursor.side_effect = timeline.cursor
    rig.recorder = Mock(output_root=rig.recorder.output_root)
    for method in ("baseline", "initial_client", "configure", "samples"):
        setattr(rig, method, Mock(spec=getattr(rig, method)))
    return rig


class LateDuplicateTraffic:
    def __init__(self, clock, failure, receive_delta):
        self.time_source = clock
        self.failure = failure
        self.receive_delta = receive_delta
        self.response_rx = 100
        self.timeline = EventTimeline(clock)
        self.source = None

    def configure(self, *args, **kwargs):
        handler = kwargs.get("request_handler")
        if not handler or self.failure == "noRequest":
            return
        raw_request = NtpPacket(
            mode=3, transmit=pack_timestamp(self.time_source.anchor_utc)
        ).encode()
        request = dict(
            sequence=11,
            kind="request",
            monotonic=self.time_source.monotonic(),
            raw_hex=raw_request.hex(),
        )
        self.timeline.events.append(request)
        handler(
            self.source,
            raw_request,
            ("192.168.2.254", 123),
            self.time_source.anchor_utc,
            request,
        )

    def reply(self, raw_request, peer, received_utc, options, request_id):
        payload = (
            NtpPacket(
                originate=raw_request[40:48],
                transmit=pack_timestamp(self.time_source.anchor_utc + 3.2),
            )
            .encode()
            .hex()
        )
        count = 2 if self.failure == "missingDuplicate" else 3
        for index in range(count):
            event_kind = "reply" if index == 0 else "duplicate"
            self.timeline.events.append(
                dict(
                    sequence=index
                    if self.failure == "staleEvents"
                    else 12 + index,
                    kind="scheduled"
                    if self.failure == "scheduledOnly"
                    else event_kind,
                    monotonic=self.time_source.monotonic()
                    + (2 if self.failure == "tooEarly" else 3.2)
                    + index * 0.1,
                    request_id=request_id + 99
                    if self.failure == "wrongRequest"
                    else request_id,
                    raw_hex="different"
                    if self.failure == "changedDuplicate" and index
                    else payload,
                )
            )

    def counters(self):
        return dict(SntpPktClientResponseRx=self.response_rx)

    def wait_once(
        self, predicate, timeout_seconds, description, interval_seconds=0.2
    ):
        self.time_source.sleep(0.6)
        result = predicate(timeout_seconds)
        if not result:
            raise AssertionError(description)
        return result

    def observe(self, duration_seconds, callback=None, interval_seconds=0.2):
        self.time_source.sleep(duration_seconds)
        self.response_rx = 100 + self.receive_delta
        return [callback(), callback()] if callback else []


class BroadcastBurstTraffic:
    def __init__(self, clock, failure, initial_offset_seconds=7200):
        self.time_source = clock
        self.failure = failure
        self.timeline = EventTimeline(clock)
        self.scheduled = 0
        self.send_at = 10.5
        self.accepted = False
        self.source_clock = None
        self.initial_offset_seconds = initial_offset_seconds

    def schedule_raw(self, raw_packet, peer, delay_seconds, kind, request_id):
        index = self.scheduled
        self.scheduled += 1
        self.send_at = self.time_source.monotonic() + delay_seconds
        if self.failure == "missingSend" and index == 39:
            return
        self.timeline.events.append(
            dict(
                sequence=0 if self.failure == "staleEvents" else 11 + index,
                kind="scheduled" if self.failure == "scheduledOnly" else kind,
                monotonic=self.send_at
                + index * (0.05 if self.failure == "slowBurst" else 0.001),
                request_id="otherBatch"
                if self.failure == "wrongBatch"
                else request_id,
                raw_hex="different"
                if self.failure == "changedPacket" and index
                else raw_packet.hex(),
            )
        )

    def clock(self):
        offset_seconds = self.initial_offset_seconds
        if (
            self.source_clock.shift.called
            and self.failure != "ignoreNewOffset"
        ):
            offset_seconds += 0.5
        if self.failure == "wrongTarget":
            offset_seconds = 3600
        elif 1.5 < self.time_source.monotonic() - self.send_at < 2.5:
            if self.failure == "clockJump":
                offset_seconds += 100
            elif self.failure == "clockBackwards":
                offset_seconds -= 100
        started_at = self.time_source.monotonic()
        self.time_source.sleep(0.03)
        return dict(
            utc_seconds=int(self.time_source.time() + offset_seconds),
            query_start_monotonic=started_at,
            monotonic=self.time_source.monotonic(),
            duration_seconds=0.05,
        )

    def status(self, *args):
        offset_ms = 0
        if self.source_clock.shift.called:
            if self.failure != "ignoreNewOffset" and (
                not self.accepted or self.failure == "neverConverges"
            ):
                offset_ms = 500
                self.accepted = True
        return dict(
            state="init" if self.failure == "notSync" else "sync",
            mode="broadcast",
            time_source="sntp",
            alarms=("N", "N", "N"),
            operation_status="local system clock synchronized",
            offset_ms=offset_ms,
        )
