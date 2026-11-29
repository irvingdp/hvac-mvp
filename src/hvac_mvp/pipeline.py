"""一則原始上報 → 讀值列、拒收列、Alarm 事件。ingest 與 ingest-shadow 共用。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from .alarms import AlarmEvent, ThresholdEvaluator
from .config import SiteConfig
from .normalize import parse
from .quality import GOOD, PRODUCTION_RULES, QualityRules, QualityTracker


@dataclass(frozen=True)
class ReadingRow:
    ts: datetime
    site: str
    mac: str
    point: str
    value: float
    quality: str
    quality_reason: str | None
    source_raw: str


@dataclass(frozen=True)
class RejectedRow:
    received_at: datetime
    site: str
    mac: str | None
    point: str | None
    reason: str
    detail: str
    payload: str


@dataclass
class Outcome:
    readings: list[ReadingRow] = field(default_factory=list)
    rejected: list[RejectedRow] = field(default_factory=list)
    alarm_events: list[AlarmEvent] = field(default_factory=list)
    seen_mac: str | None = None  # 設備有上報（即使部分值被拒收）


class SiteState:
    def __init__(self, site: SiteConfig, rules: QualityRules, active_alarms: set[tuple[str, str, str]]):
        self.site = site
        self.quality = QualityTracker(rules)
        self.alarms = ThresholdEvaluator(site)
        self.alarms.restore(active_alarms)


class Pipeline:
    def __init__(self, sites: dict[str, SiteConfig], rules: QualityRules = PRODUCTION_RULES,
                 load_active_alarms: Callable[[str], set[tuple[str, str, str]]] = lambda _site: set(),
                 evaluate_alarms: bool = True):
        self.sites = sites
        self.rules = rules
        self.load_active_alarms = load_active_alarms
        self.evaluate_alarms = evaluate_alarms
        self.states: dict[str, SiteState] = {}

    def state(self, site_id: str) -> SiteState:
        st = self.states.get(site_id)
        if st is None:
            # 第一次在這個實例看到這個案場（啟動或 rebalance 後）：以 DB 為準載入 active Alarm（ADR 0001）
            site = self.sites[site_id]
            st = self.states[site_id] = SiteState(site, self.rules, self.load_active_alarms(site_id))
        return st

    def forget(self, site_ids: set[str]) -> None:
        for s in site_ids:
            self.states.pop(s, None)

    def process(self, site_id: str, raw: bytes, received_at: datetime) -> Outcome:
        out = Outcome()
        payload_text = raw.decode("utf-8", errors="replace")
        site = self.sites.get(site_id)
        if site is None:
            out.rejected.append(RejectedRow(received_at, site_id, None, None, "unknown_site", "", payload_text))
            return out
        result = parse(site, raw, received_at)
        for r in result.rejections:
            out.rejected.append(RejectedRow(received_at, site_id, result.mac, r.point, r.reason, r.detail, payload_text))
        if result.mac is None or result.ts is None:
            return out
        out.seen_mac = result.mac

        st = self.state(site_id)
        good: dict[str, float] = {}
        for v in result.values:
            quality, reason = st.quality.assess(result.mac, v.point, result.ts, v.value)
            out.readings.append(ReadingRow(result.ts, site_id, result.mac, v.point, v.value, quality, reason, v.source_raw))
            if quality == GOOD:
                good[v.point] = v.value
        if self.evaluate_alarms:
            out.alarm_events = st.alarms.evaluate(result.mac, result.ts, good)
        return out
