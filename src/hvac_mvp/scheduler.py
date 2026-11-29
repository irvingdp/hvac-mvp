"""scheduler：定期檢查通訊中斷。通訊中斷不屬於任何一筆讀值，所以不在 ingest 判斷（ADR 0001）。"""

from __future__ import annotations

import time

from prometheus_client import Counter, Gauge

from . import common
from .alarms import COMM_LOSS, COMM_LOSS_POINT, CommLossHold
from .config import all_sites

log = common.setup("scheduler")

INTERVAL = 10
CHECKS = Counter("hvac_scheduler_checks", "Comm-loss check runs")
EVENTS = Counter("hvac_scheduler_alarm_events", "Comm-loss alarm events", ["action"])
SILENT = Gauge("hvac_scheduler_silent_devices", "Devices currently in comm loss")


def check(conn, hold: CommLossHold) -> None:
    sites = all_sites()
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT mac, last_seen, now() - last_seen FROM device_last_seen")
        seen = {mac: (last, age.total_seconds()) for mac, last, age in cur.fetchall()}
        cur.execute("SELECT mac FROM alarms WHERE kind = %s AND cleared_at IS NULL", (COMM_LOSS,))
        active = {r[0] for r in cur.fetchall()}
        silent_now = sum(
            1 for site in sites.values() for d in site.devices
            if d.mac in seen and seen[d.mac][1] > site.comm_loss_seconds)
        # 超過一半的設備同時沒上報：是平台這端（bridge / Kafka / ingest）停了，不是設備通訊中斷
        platform_outage = seen and silent_now > len(seen) / 2
        if platform_outage:
            log.warning("%d/%d devices silent: treating as platform outage, not raising comm loss", silent_now, len(seen))
        may_raise = hold.may_raise(time.time(), bool(platform_outage))
        if not may_raise and not platform_outage and silent_now:
            log.info("platform just resumed: holding comm loss for %d silent device(s)", silent_now)
        silent = 0
        for site in sites.values():
            for d in site.devices:
                if d.mac not in seen:
                    continue  # 從未上報過的設備：還沒上線，不算中斷
                last, age = seen[d.mac]
                if age > site.comm_loss_seconds:
                    silent += 1
                    if d.mac not in active and may_raise:
                        cur.execute("""
                            INSERT INTO alarms (site, mac, point, kind, started_at, trigger_value, threshold)
                            VALUES (%s, %s, %s, %s, now(), %s, %s)
                            ON CONFLICT (mac, point, kind) WHERE cleared_at IS NULL DO NOTHING""",
                                    (site.site, d.mac, COMM_LOSS_POINT, COMM_LOSS, age, site.comm_loss_seconds))
                        EVENTS.labels("raise").inc()
                        log.info("comm loss raised %s/%s (silent %.0fs)", site.site, d.mac, age)
                elif d.mac in active:
                    cur.execute("""
                        UPDATE alarms SET cleared_at = %s, clear_reason = 'reporting_again'
                        WHERE mac = %s AND kind = %s AND cleared_at IS NULL""", (last, d.mac, COMM_LOSS))
                    EVENTS.labels("clear").inc()
                    log.info("comm loss cleared %s/%s", site.site, d.mac)
    SILENT.set(silent)
    CHECKS.inc()


def main() -> None:
    common.start_metrics()
    conn = common.connect_db()
    # 暫停期 = 最長的通訊中斷門檻；間隔超過 3 個檢查週期就當作剛睡醒
    hold = CommLossHold(hold_s=max(s.comm_loss_seconds for s in all_sites().values()),
                        gap_s=3 * INTERVAL, now=time.time())
    log.info("checking comm loss every %ss", INTERVAL)
    while True:
        started = time.monotonic()
        try:
            check(conn, hold)
        except Exception:
            log.exception("comm-loss check failed")
            conn.rollback()
        time.sleep(max(0.0, INTERVAL - (time.monotonic() - started)))
