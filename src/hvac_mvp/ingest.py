"""ingest ×N：consumer group「ingest」。解析、品質、Threshold Alarm，批次寫入 TimescaleDB。

寫入語意是 at-least-once（ADR 0007）：一批資料在同一個 DB transaction 寫完之後，才 commit Kafka offset；
重播造成的重複讀值靠 (mac, point, ts) 去重。
"""

from __future__ import annotations

import signal
import time
from datetime import datetime, timezone

import psycopg
from confluent_kafka import Consumer, KafkaException, TopicPartition
from prometheus_client import Counter, Gauge, Histogram

from . import common
from .alarms import AlarmEvent
from .config import all_sites
from .pipeline import Outcome, Pipeline, ReadingRow, RejectedRow

log = common.setup("ingest")

BATCH_MAX = 500
BATCH_SECONDS = 1.0

MESSAGES = Counter("hvac_ingest_messages", "Raw payloads consumed")
WRITTEN = Counter("hvac_ingest_readings_written", "Readings inserted (after dedupe)", ["quality"])
SUSPECT = Counter("hvac_ingest_suspect", "Suspect readings by reason (before dedupe)", ["reason"])
DUPLICATES = Counter("hvac_ingest_duplicates", "Readings dropped by dedupe (replays)")
REJECTED = Counter("hvac_ingest_rejected", "Rejected values or payloads", ["reason"])
ALARM_EVENTS = Counter("hvac_ingest_alarm_events", "Alarm raise/clear events", ["action"])
BATCH_SECONDS_H = Histogram("hvac_ingest_batch_seconds", "Time to write one batch")
ASSIGNED = Gauge("hvac_ingest_assigned_partitions", "Partitions currently assigned")
REBALANCES = Counter("hvac_ingest_rebalances", "Partition assignments received")

READING_COLS = ("ts", "site", "mac", "point", "value", "quality", "quality_reason", "source_raw")
REJECTED_COLS = ("received_at", "site", "mac", "point", "reason", "detail", "payload")


class Batch:
    def __init__(self) -> None:
        self.readings: list[ReadingRow] = []
        self.rejected: list[RejectedRow] = []
        self.alarm_events: list[AlarmEvent] = []
        self.last_seen: dict[str, tuple[str, datetime]] = {}
        self.messages = 0
        self.started = time.monotonic()

    def add(self, site: str, out: Outcome, received_at: datetime) -> None:
        self.messages += 1
        self.readings += out.readings
        self.rejected += out.rejected
        self.alarm_events += out.alarm_events
        if out.seen_mac:
            self.last_seen[out.seen_mac] = (site, received_at)

    def due(self) -> bool:
        return len(self.readings) >= BATCH_MAX or (self.messages and time.monotonic() - self.started >= BATCH_SECONDS)


def write_batch(conn: psycopg.Connection, b: Batch) -> None:
    with conn.transaction(), conn.cursor() as cur:
        inserted = suspect = 0
        if b.readings:
            cur.execute("CREATE TEMP TABLE IF NOT EXISTS readings_stage (LIKE readings) ON COMMIT DELETE ROWS")
            with cur.copy(f"COPY readings_stage ({', '.join(READING_COLS)}) FROM STDIN") as copy:
                for r in b.readings:
                    copy.write_row((r.ts, r.site, r.mac, r.point, r.value, r.quality, r.quality_reason, r.source_raw))
            cur.execute(f"""
                WITH ins AS (
                    INSERT INTO readings ({', '.join(READING_COLS)})
                    SELECT {', '.join(READING_COLS)} FROM readings_stage
                    ON CONFLICT (mac, point, ts) DO NOTHING
                    RETURNING quality)
                SELECT count(*), count(*) FILTER (WHERE quality = 'suspect') FROM ins""")
            inserted, suspect = cur.fetchone()
        if b.rejected:
            with cur.copy(f"COPY rejected_payloads ({', '.join(REJECTED_COLS)}) FROM STDIN") as copy:
                for r in b.rejected:
                    copy.write_row((r.received_at, r.site, r.mac, r.point, r.reason, r.detail, r.payload))
        for e in b.alarm_events:
            if e.action == "raise":
                cur.execute("""
                    INSERT INTO alarms (site, mac, point, kind, started_at, trigger_value, threshold)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (mac, point, kind) WHERE cleared_at IS NULL DO NOTHING""",
                            (e.site, e.mac, e.point, e.kind, e.ts, e.value, e.threshold))
            else:
                cur.execute("""
                    UPDATE alarms SET cleared_at = %s, clear_reason = %s
                    WHERE mac = %s AND point = %s AND kind = %s AND cleared_at IS NULL""",
                            (e.ts, e.reason, e.mac, e.point, e.kind))
        if b.last_seen:
            cur.executemany("""
                INSERT INTO device_last_seen (mac, site, last_seen) VALUES (%s, %s, %s)
                ON CONFLICT (mac) DO UPDATE SET last_seen = GREATEST(device_last_seen.last_seen, EXCLUDED.last_seen)""",
                            [(mac, site, ts) for mac, (site, ts) in b.last_seen.items()])
        if inserted:
            cur.execute("INSERT INTO platform_meta (key, value) VALUES ('first_reading_at', now()) ON CONFLICT DO NOTHING")
        cur.execute("""
            UPDATE platform_counters SET value = value + CASE name
                WHEN 'readings' THEN %s::bigint WHEN 'suspect' THEN %s::bigint WHEN 'rejected' THEN %s::bigint END
            WHERE name IN ('readings', 'suspect', 'rejected')""", (inserted, suspect, len(b.rejected)))

    WRITTEN.labels("good").inc(inserted - suspect)
    WRITTEN.labels("suspect").inc(suspect)
    DUPLICATES.inc(len(b.readings) - inserted)
    for r in b.rejected:
        REJECTED.labels(r.reason).inc()
    for r in b.readings:
        if r.quality_reason:
            SUSPECT.labels(r.quality_reason).inc()
    for e in b.alarm_events:
        ALARM_EVENTS.labels(e.action).inc()
        log.info("alarm %s %s %s/%s %s value=%.2f", e.action, e.kind, e.site, e.mac, e.point, e.value or 0)


def main() -> None:
    common.start_metrics()
    common.ensure_raw_topic(log)
    conn = common.connect_db()
    sites = all_sites()

    def load_active(site_id: str) -> set[tuple[str, str, str]]:
        with conn.cursor() as cur:
            cur.execute("SELECT mac, point, kind FROM alarms WHERE site = %s AND cleared_at IS NULL AND kind <> 'comm_loss'",
                        (site_id,))
            rows = {tuple(r) for r in cur.fetchall()}
        conn.commit()
        if rows:
            log.info("restored %d active alarm(s) for %s", len(rows), site_id)
        return rows

    pipeline = Pipeline(sites, load_active_alarms=load_active)
    site_partition: dict[str, int] = {}
    batch = Batch()
    consumer = Consumer({
        "bootstrap.servers": common.KAFKA,
        "group.id": "ingest",
        "client.id": common.INSTANCE,
        "group.instance.id": common.INSTANCE,  # static membership：重啟後拿回同樣的 partition
        "session.timeout.ms": 15000,
        "partition.assignment.strategy": "range",
        "enable.auto.commit": False,
        "auto.offset.reset": "earliest",
    })

    def flush_and_commit() -> None:
        nonlocal batch
        if not batch.messages:
            return
        with BATCH_SECONDS_H.time():
            write_batch(conn, batch)
        try:
            consumer.commit(asynchronous=False)
        except KafkaException as e:
            log.warning("offset commit failed (will replay, deduped): %s", e)
        batch = Batch()

    def on_assign(c: Consumer, parts: list[TopicPartition]) -> None:
        REBALANCES.inc()
        ASSIGNED.set(len(parts))
        log.info("assigned partitions %s", sorted(p.partition for p in parts))

    def on_revoke(c: Consumer, parts: list[TopicPartition]) -> None:
        flush_and_commit()
        revoked = {p.partition for p in parts}
        pipeline.forget({s for s, p in site_partition.items() if p in revoked})
        ASSIGNED.set(0)
        log.info("revoked partitions %s", sorted(revoked))

    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    consumer.subscribe([common.RAW_TOPIC], on_assign=on_assign, on_revoke=on_revoke)
    log.info("consuming %s as %s", common.RAW_TOPIC, common.INSTANCE)
    while not stopping:
        for msg in consumer.consume(num_messages=BATCH_MAX, timeout=0.5):
            if msg.error():
                log.warning("kafka error: %s", msg.error())
                continue
            MESSAGES.inc()
            site = (msg.key() or b"").decode("utf-8", errors="replace")
            site_partition[site] = msg.partition()
            headers = dict(msg.headers() or [])
            received_ms = int(headers.get("received_at", b"0") or 0) or msg.timestamp()[1]
            received_at = datetime.fromtimestamp(received_ms / 1000, timezone.utc)
            batch.add(site, pipeline.process(site, msg.value(), received_at), received_at)
        if batch.due():
            flush_and_commit()
    flush_and_commit()
    consumer.close()
