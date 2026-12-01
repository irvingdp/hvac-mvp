"""ingest-shadow ×N：consumer group「ingest-shadow」，看到與 ingest 同一批原始上報。

用「候選版」品質規則與正式版規則各算一次，只統計結果不同的讀值，不寫入 readings。
新增一個 consumer group 不影響正式流量：這就是 slide 04 的 live debug。
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from confluent_kafka import Consumer
from prometheus_client import Counter

from . import common
from .config import all_sites
from .pipeline import Pipeline
from .quality import CANDIDATE_DESCRIPTION, CANDIDATE_RULES, PRODUCTION_RULES

log = common.setup("ingest-shadow")

COMPARED = Counter("hvac_shadow_compared", "Readings compared")
DIFFS = Counter("hvac_shadow_diffs", "Readings whose quality differs", ["prod", "candidate"])
MESSAGES = Counter("hvac_shadow_messages", "Raw payloads consumed")


def main() -> None:
    common.start_metrics()
    common.ensure_raw_topic(log)
    conn = common.connect_db(autocommit=True)
    sites = all_sites()
    prod = Pipeline(sites, PRODUCTION_RULES, evaluate_alarms=False)
    candidate = Pipeline(sites, CANDIDATE_RULES, evaluate_alarms=False)
    consumer = Consumer({
        "bootstrap.servers": common.KAFKA,
        "group.id": "ingest-shadow",
        "client.id": common.INSTANCE,
        "group.instance.id": common.INSTANCE,
        "session.timeout.ms": 15000,
        "partition.assignment.strategy": "range",
        "auto.offset.reset": "latest",
        "enable.auto.commit": True,
    })
    consumer.subscribe([common.RAW_TOPIC],
                       on_assign=lambda c, p: log.info("assigned partitions %s", sorted(x.partition for x in p)))
    log.info("shadow comparing: %s", CANDIDATE_DESCRIPTION)
    samples: list[tuple] = []
    last_flush = time.monotonic()
    while True:
        for msg in consumer.consume(num_messages=500, timeout=0.5):
            if msg.error():
                continue
            MESSAGES.inc()
            site = (msg.key() or b"").decode("utf-8", errors="replace")
            received_at = datetime.fromtimestamp(msg.timestamp()[1] / 1000, timezone.utc)
            a = prod.process(site, msg.value(), received_at).readings
            b = candidate.process(site, msg.value(), received_at).readings
            for ra, rb in zip(a, b):
                COMPARED.inc()
                if ra.quality != rb.quality:
                    DIFFS.labels(ra.quality, rb.quality).inc()
                    samples.append((ra.ts, ra.site, ra.mac, ra.point, ra.value, ra.quality, rb.quality, rb.quality_reason))
        if samples and time.monotonic() - last_flush > 5:
            with conn.cursor() as cur:
                cur.executemany("""INSERT INTO shadow_diffs (ts, site, mac, point, value, prod_quality, candidate_quality,
                                   candidate_reason) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""", samples[-50:])
            samples.clear()
            last_flush = time.monotonic()
