from __future__ import annotations

import logging
import os
import time

import psycopg
from prometheus_client import start_http_server

KAFKA = os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092")
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
DATABASE_URL = os.environ.get("DATABASE_URL", "")  # 由 docker-compose 從 .env 的 POSTGRES_PASSWORD 組出來；不在程式裡放預設密碼
INSTANCE = os.environ.get("INSTANCE", os.environ.get("HOSTNAME", "local"))
METRICS_PORT = int(os.environ.get("METRICS_PORT", "9100"))

RAW_TOPIC = "raw"
RAW_PARTITIONS = 6
READINGS_TOPIC_FILTER = "sites/+/readings"
FAULTS_TOPIC = "simulator/faults"
SIM_STATUS_TOPIC = "simulator/status"


def setup(service: str) -> logging.Logger:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format=f"%(asctime)s {service}[{INSTANCE}] %(levelname)s %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return logging.getLogger(service)


def start_metrics() -> None:
    start_http_server(METRICS_PORT)


def connect_db(autocommit: bool = False, retries: int = 60) -> psycopg.Connection:
    for attempt in range(retries):
        try:
            return psycopg.connect(DATABASE_URL, autocommit=autocommit)
        except psycopg.OperationalError:
            if attempt == retries - 1:
                raise
            time.sleep(2)
    raise AssertionError


def ensure_raw_topic(log: logging.Logger) -> None:
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": KAFKA})
    for _ in range(60):
        try:
            topics = admin.list_topics(timeout=5).topics
            break
        except Exception:  # broker 尚未就緒
            time.sleep(2)
    else:
        raise RuntimeError("Kafka 無法連線")
    if RAW_TOPIC in topics:
        return
    fut = admin.create_topics(
        [NewTopic(RAW_TOPIC, num_partitions=RAW_PARTITIONS, replication_factor=1,
                  config={"retention.ms": str(24 * 3600 * 1000)})]
    )[RAW_TOPIC]
    try:
        fut.result()
        log.info("created topic %s with %d partitions", RAW_TOPIC, RAW_PARTITIONS)
    except Exception as e:  # 另一個實例同時建立
        if "TOPIC_ALREADY_EXISTS" not in str(e):
            raise
