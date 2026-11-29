"""Threshold Alarm 判斷（純邏輯，無 I/O）。

一個 ThresholdEvaluator 負責一個案場；它只會在擁有該案場 partition 的 ingest
實例裡存在（ADR 0001）。只有 good 讀值會送進來。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .config import SiteConfig

HIGH, LOW = "threshold_high", "threshold_low"
COMM_LOSS = "comm_loss"
COMM_LOSS_POINT = "-"


class CommLossHold:
    """平台剛恢復時，先暫停觸發通訊中斷。

    scheduler 剛啟動、電腦剛睡醒（兩次檢查間隔遠大於預期）、或平台停擺剛結束時，
    各服務恢復的速度不一樣：部分設備的最後上報時間還沒更新，會被誤判成通訊中斷。
    暫停 hold_s 秒（一個判定門檻），讓每台設備都有機會先回報一次；這段時間只解除、不觸發。
    時間用牆上時鐘（秒），睡眠期間它會繼續走，所以醒來後看得出間隔。
    """

    def __init__(self, hold_s: float, gap_s: float, now: float):
        self.hold_s, self.gap_s = hold_s, gap_s
        self.until = now + hold_s
        self.last = now
        self.was_outage = False

    def may_raise(self, now: float, platform_outage: bool) -> bool:
        if now - self.last > self.gap_s or (self.was_outage and not platform_outage):
            self.until = max(self.until, now + self.hold_s)
        self.last, self.was_outage = now, platform_outage
        return not platform_outage and now >= self.until


@dataclass(frozen=True)
class AlarmEvent:
    action: str  # "raise" | "clear"
    site: str
    mac: str
    point: str
    kind: str
    ts: datetime
    value: float | None = None
    threshold: float | None = None
    reason: str = ""


@dataclass
class _Run:
    running: bool
    since: datetime | None  # None：不知道何時開機（例如 rebalance 後），不套用寬限


class ThresholdEvaluator:
    def __init__(self, site: SiteConfig):
        self.site = site
        self.active: set[tuple[str, str, str]] = set()  # (mac, point, kind)
        self._run: dict[str, _Run] = {}

    def restore(self, active: set[tuple[str, str, str]]) -> None:
        self.active |= active

    def _update_run(self, mac: str, ts: datetime, run_value: float | None) -> _Run | None:
        run = self._run.get(mac)
        if run_value is None:
            return run
        running = run_value >= 0.5
        if run is None:
            run = self._run[mac] = _Run(running, None)
        elif running and not run.running:
            run.running, run.since = True, ts
        elif not running:
            run.running, run.since = False, None
        return run

    def evaluate(self, mac: str, ts: datetime, values: dict[str, float]) -> list[AlarmEvent]:
        run = self._update_run(mac, ts, values.get("run_status"))
        running = run is not None and run.running
        events: list[AlarmEvent] = []

        def emit(action: str, point: str, kind: str, v: float | None, th: float | None, reason: str):
            key = (mac, point, kind)
            if action == "raise":
                self.active.add(key)
            else:
                self.active.discard(key)
            events.append(AlarmEvent(action, self.site.site, mac, point, kind, ts, v, th, reason))

        for t in self.site.alarm_thresholds:
            high_on = (mac, t.point, HIGH) in self.active
            low_on = (mac, t.point, LOW) in self.active
            if t.only_when_running and not running:
                if high_on:
                    emit("clear", t.point, HIGH, values.get(t.point), t.high, "device_stopped")
                if low_on:
                    emit("clear", t.point, LOW, values.get(t.point), t.low, "device_stopped")
                continue
            v = values.get(t.point)
            if v is None:
                continue
            in_grace = (
                t.only_when_running
                and run is not None
                and run.since is not None
                and ts - run.since < timedelta(minutes=t.startup_grace_minutes)
            )
            if t.high is not None:
                if not high_on and v > t.high and not in_grace:
                    emit("raise", t.point, HIGH, v, t.high, "above_high")
                elif high_on and v < t.high - t.deadband:
                    emit("clear", t.point, HIGH, v, t.high, "back_in_range")
            if t.low is not None:
                if not low_on and v < t.low and not in_grace:
                    emit("raise", t.point, LOW, v, t.low, "below_low")
                elif low_on and v > t.low + t.deadband:
                    emit("clear", t.point, LOW, v, t.low, "back_in_range")
        return events
