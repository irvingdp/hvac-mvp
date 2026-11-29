"""suspect 判定：跳點、卡死。需要每台設備每個點位的歷史，所以是有狀態的。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .points import POINTS

GOOD, SUSPECT = "good", "suspect"


@dataclass(frozen=True)
class QualityRules:
    """品質規則的參數。正式版與 shadow 候選版各一組。"""

    stuck_minutes: float = 15
    rate_overrides: dict[str, float] = field(default_factory=dict)
    # 連續幾筆跳點後，承認這是新的水位（避免參考值永遠過時）
    accept_new_level_after: int = 3

    def max_rate(self, point: str) -> float | None:
        return self.rate_overrides.get(point, POINTS[point].max_rate_per_min)


PRODUCTION_RULES = QualityRules()


@dataclass
class _History:
    ref_ts: datetime
    ref_value: float  # 最後一筆可信值，作為跳點的比較基準
    last_ts: datetime
    last_value: float
    unchanged_since: datetime
    consecutive_spikes: int = 0


class QualityTracker:
    def __init__(self, rules: QualityRules = PRODUCTION_RULES):
        self.rules = rules
        self._h: dict[tuple[str, str], _History] = {}

    def assess(self, mac: str, point: str, ts: datetime, value: float) -> tuple[str, str | None]:
        spec = POINTS[point]
        key = (mac, point)
        h = self._h.get(key)
        if h is None:
            self._h[key] = _History(ts, value, ts, value, ts)
            return GOOD, None
        if ts <= h.last_ts:  # 重播或亂序：不更新狀態
            return GOOD, None

        # 卡死
        if value != h.last_value:
            h.unchanged_since = ts
        stuck = spec.stuck_check and ts - h.unchanged_since >= timedelta(minutes=self.rules.stuck_minutes)
        h.last_ts, h.last_value = ts, value

        # 跳點
        spike = False
        max_rate = self.rules.max_rate(point)
        if max_rate is not None:
            minutes = (ts - h.ref_ts).total_seconds() / 60
            if minutes > 0 and abs(value - h.ref_value) / minutes > max_rate:
                h.consecutive_spikes += 1
                spike = h.consecutive_spikes < self.rules.accept_new_level_after
        if not spike:
            h.ref_ts, h.ref_value, h.consecutive_spikes = ts, value, 0

        if spike:
            return SUSPECT, "spike"
        if stuck:
            return SUSPECT, "stuck"
        return GOOD, None


# 候選版（ingest-shadow 用）：跳點門檻從 6 收緊到 4 °C/min、卡死從 15 縮短到 10 分鐘
CANDIDATE_RULES = QualityRules(stuck_minutes=10, rate_overrides={"chw_supply_temp": 4.0})
CANDIDATE_DESCRIPTION = "候選版品質規則：跳點門檻 6→4 °C/min、卡死 15→10 分鐘"
