"""参考时钟只影响测试报文，不修改操作系统时间。"""

import math
import threading
import time


class ReferenceClock:
    def __init__(self, offset_seconds=0, time_source=None):
        self.time_source = time if time_source is None else time_source
        self.clock_lock = threading.RLock()
        self.set_offset(offset_seconds)

    def now(self):
        with self.clock_lock:
            return (
                self.anchor_utc
                + self.time_source.monotonic()
                - self.anchor_monotonic
            )

    def set_target(self, target_utc):
        if not math.isfinite(target_utc):
            raise ValueError("参考时间必须是有限数。")
        with self.clock_lock:
            self.anchor_monotonic = self.time_source.monotonic()
            self.anchor_utc = target_utc

    def set_offset(self, offset_seconds):
        self.set_target(self.time_source.time() + offset_seconds)

    def shift(self, offset_seconds):
        with self.clock_lock:
            self.set_target(self.now() + offset_seconds)
