"""mqtt-bridge：單一實例，把 MQTT 上報原樣轉送到 Kafka topic raw，key = 案場 ID。

不解析、不驗證：解析屬於 ingest，這裡只負責「不掉資料」。
"""

from __future__ import annotations

import time

import paho.mqtt.client as mqtt
from confluent_kafka import Producer
from prometheus_client import Counter

from . import common

log = common.setup("mqtt-bridge")

RECEIVED = Counter("hvac_bridge_received", "MQTT messages received")
FORWARDED = Counter("hvac_bridge_forwarded", "Messages acknowledged by Kafka")
FAILED = Counter("hvac_bridge_failed", "Messages Kafka failed to accept")


def main() -> None:
    common.start_metrics()
    common.ensure_raw_topic(log)
    producer = Producer({
        "bootstrap.servers": common.KAFKA,
        "client.id": "mqtt-bridge",
        "acks": "all",
        "enable.idempotence": True,
        "linger.ms": 50,
        "compression.type": "lz4",
    })

    def delivered(err, msg):
        if err:
            FAILED.inc()
            log.error("kafka delivery failed: %s", err)
        else:
            FORWARDED.inc()

    def on_connect(client, userdata, flags, reason_code, properties):
        log.info("connected to mosquitto (%s), subscribing %s", reason_code, common.READINGS_TOPIC_FILTER)
        client.subscribe(common.READINGS_TOPIC_FILTER, qos=1)

    def on_message(client, userdata, msg):
        RECEIVED.inc()
        site = msg.topic.split("/")[1]
        received_at = str(int(time.time() * 1000)).encode()
        while True:
            try:
                producer.produce(common.RAW_TOPIC, key=site, value=msg.payload,
                                 headers={"mqtt_topic": msg.topic.encode(), "received_at": received_at},
                                 on_delivery=delivered)
                break
            except BufferError:  # 本地佇列滿：等 Kafka 消化
                producer.poll(0.1)
        producer.poll(0)

    # clean_start=False + 固定 client id：bridge 重啟期間的 QoS 1 訊息由 Mosquitto 暫存
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="mqtt-bridge",
                         protocol=mqtt.MQTTv5)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect_async(common.MQTT_HOST, common.MQTT_PORT, clean_start=False,
                         properties=_session_expiry())
    client.loop_start()
    while True:
        producer.poll(0.5)


def _session_expiry():
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.properties import Properties

    props = Properties(PacketTypes.CONNECT)
    props.SessionExpiryInterval = 3600
    return props
