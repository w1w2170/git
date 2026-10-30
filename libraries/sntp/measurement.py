"""用整秒 CLI 的秒沿和查询时间窗口约束设备时钟相位。"""

import statistics

from libraries.sntp.checks import require


class ClockPhase:
    """相位为设备 UTC 秒数减主机单调秒数，不依赖设备 offset。"""

    def __init__(self):
        self.samples = []
        self.transitions = 0
        self.lower = None
        self.upper = None
        self.sampling_gaps = []

    def add(self, sample):
        if self.samples:
            previous = self.samples[-1]
            increment = sample["utc_seconds"] - previous["utc_seconds"]
            gap = sample["query_start_monotonic"] - previous["monotonic"]
            if gap > 0.25:
                for anchor in (previous, self.samples[0]):
                    elapsed_min = (
                        sample["query_start_monotonic"] - anchor["monotonic"]
                    )
                    elapsed_max = (
                        sample["monotonic"] - anchor["query_start_monotonic"]
                    )
                    clock_increment = (
                        sample["utc_seconds"] - anchor["utc_seconds"]
                    )
                    require(
                        clock_increment >= 0
                        and elapsed_min - 1
                        <= clock_increment
                        <= elapsed_max + 1,
                        "采样空档内设备时钟停止推进、回退或发生异常跳变。",
                    )
                self.sampling_gaps.append(
                    dict(
                        start=previous["monotonic"],
                        end=sample["query_start_monotonic"],
                        clock_increment=increment,
                    )
                )
                self.transitions = 0
                self.samples.append(sample)
                return
            require(
                increment in (0, 1),
                "秒沿采样期间设备时钟停止正常推进或发生异常跳变。",
            )
            if increment == 1:
                lower = sample["utc_seconds"] - sample["monotonic"]
                upper = (
                    sample["utc_seconds"] - previous["query_start_monotonic"]
                )
                self.lower = (
                    lower if self.lower is None else max(self.lower, lower)
                )
                self.upper = (
                    upper if self.upper is None else min(self.upper, upper)
                )
                require(
                    self.lower <= self.upper,
                    "多个秒沿不符合连续自然走时，不能作为稳定时钟证据。",
                )
                self.transitions += 1
        self.samples.append(sample)

    def result(self):
        if self.transitions < 2:
            return None
        return dict(
            lower=self.lower,
            upper=self.upper,
            uncertainty_seconds=self.upper - self.lower,
            transitions=self.transitions,
        )


def check_phase_near(phase, expected_phase, tolerance_seconds=0.2):
    require(
        expected_phase - tolerance_seconds <= phase["lower"]
        and phase["upper"] <= expected_phase + tolerance_seconds,
        "设备实际时钟相位未跟随本轮参考，或采纳了本应拒绝的偏移。"
        f"相位范围={phase}，预期={expected_phase:.6f}。",
    )


def check_phase_shift(before, after, expected_seconds, tolerance_seconds=0.2):
    lower = after["lower"] - before["upper"]
    upper = after["upper"] - before["lower"]
    require(
        expected_seconds - tolerance_seconds <= lower
        and upper <= expected_seconds + tolerance_seconds,
        f"实际时钟变化范围 [{lower:.3f}, {upper:.3f}] 秒，"
        f"不符合预期 {expected_seconds:g} 秒。",
    )


def check_request_intervals(events, configured_seconds):
    """首轮调度等待独立处理；稳定阶段至少五个间隔。"""
    intervals = [
        right["monotonic"] - left["monotonic"]
        for left, right in zip(events, events[1:])
    ]
    require(len(intervals) >= 5, "稳定请求间隔样本不足五个。")
    require(
        all(
            configured_seconds - 0.1 <= value <= configured_seconds + 1.5
            for value in intervals
        ),
        f"请求周期未跟随 {configured_seconds} 秒配置：{intervals}",
    )
    require(
        configured_seconds - 0.1
        <= statistics.median(intervals)
        <= configured_seconds + 0.3,
        f"稳定请求周期中位数未跟随 {configured_seconds} 秒配置：{intervals}",
    )
    return intervals
