"""api ×N：查詢、即時推送（SSE）、故障注入。本身不存狀態，任何一台都能回應任何請求。

即時資料來源：
- TimescaleDB：Alarm、平台運行時間、讀值
- Prometheus：各服務的流量與 uptime（不掛 Docker socket）
- Kafka admin：consumer group 的 partition 分配與 lag
- Kafka「api-tap-<實例>」consumer group：原始上報即時串流（新 group 不影響 ingest）
- MQTT：simulator 狀態、Mosquitto $SYS uptime
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import paho.mqtt.client as mqtt
from confluent_kafka import Consumer, ConsumerGroupTopicPartitions, TopicPartition
from confluent_kafka.admin import AdminClient, OffsetSpec
from fastapi import FastAPI, HTTPException
from prometheus_client import Counter, make_asgi_app
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from . import common
from .config import all_sites, site_yaml
from .points import POINTS, UNIT_LABEL
from .quality import CANDIDATE_DESCRIPTION
from .sse import LimitedSSE, SharedCache, StreamLimiter

log = common.setup("api")

PROM_URL = os.environ.get("PROM_URL", "http://prometheus:9090")
MANUAL_FAULTS = {"overheat", "spike", "comm_loss"}
MANUAL_DURATION_S = 180
MANUAL_COOLDOWN_S = 60
GROUPS = ("ingest", "ingest-shadow")

TAP_MESSAGES = Counter("hvac_api_tap_messages", "Raw payloads seen by the api tap")
FAULT_REQUESTS = Counter("hvac_api_fault_requests", "Manual fault injection requests", ["result"])

pool = ConnectionPool(common.DATABASE_URL, min_size=1, max_size=8, open=False, timeout=5,
                      kwargs={"autocommit": True, "row_factory": dict_row})
# 背景收集器有自己的連線：公開請求用光 pool 時，總覽快照仍會更新
collector_pool = ConnectionPool(common.DATABASE_URL, min_size=1, max_size=2, open=False,
                                kwargs={"autocommit": True, "row_factory": dict_row})

STREAM_INTERVAL_S = 2
MAX_STREAMS = 200  # 每個 api 實例的 SSE 連線上限；超過回 503，前端會改用輪詢
streams = StreamLimiter(MAX_STREAMS)
# ttl 略短於推送間隔，避免每次都剛好拿到上一輪的資料；concurrency 低於 pool 上限，留連線給其他端點
cache = SharedCache(ttl=1.5, concurrency=4)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat() if dt else None


# ---- 背景收集器 ---------------------------------------------------------------------
class Live:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.snapshot: dict = {"ready": False}
        self.raw_by_site: dict[str, deque] = {}
        self.raw_recent: deque = deque(maxlen=30)
        self.sim_status: dict = {}
        self.mosquitto: dict = {}
        self.slow: dict = {}

    # MQTT：simulator 狀態與 Mosquitto $SYS
    def start_mqtt(self) -> mqtt.Client:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"api-{common.INSTANCE}")

        def on_connect(c, *_):
            c.subscribe([(common.SIM_STATUS_TOPIC, 1), ("$SYS/broker/uptime", 0),
                         ("$SYS/broker/clients/connected", 0), ("$SYS/broker/load/messages/received/1min", 0)])

        def on_message(c, userdata, msg):
            if msg.topic == common.SIM_STATUS_TOPIC:
                self.sim_status = json.loads(msg.payload)
            else:
                self.mosquitto[msg.topic.rsplit("/", 1)[-1] if "uptime" in msg.topic else msg.topic] = msg.payload.decode()

        client.on_connect, client.on_message = on_connect, on_message
        client.connect_async(common.MQTT_HOST, common.MQTT_PORT)
        client.loop_start()
        return client

    # Kafka tap：把原始上報原樣留一份給「案場詳情」與「即時上報」
    def run_tap(self) -> None:
        consumer = Consumer({
            "bootstrap.servers": common.KAFKA,
            "group.id": f"api-tap-{common.INSTANCE}",
            "client.id": f"api-tap-{common.INSTANCE}",
            "auto.offset.reset": "latest",
            "enable.auto.commit": False,
        })
        consumer.subscribe([common.RAW_TOPIC])
        while True:
            for msg in consumer.consume(200, timeout=1.0):
                if msg.error():
                    continue
                TAP_MESSAGES.inc()
                site = (msg.key() or b"").decode("utf-8", errors="replace")
                item = {"site": site, "partition": msg.partition(), "offset": msg.offset(),
                        "received_at": msg.timestamp()[1] / 1000,
                        "payload": msg.value().decode("utf-8", errors="replace")}
                with self.lock:
                    self.raw_by_site.setdefault(site, deque(maxlen=20)).appendleft(item)
                    self.raw_recent.appendleft(item)

    # 每 2 秒：組出總覽頁需要的全部資料
    def run_collector(self) -> None:
        admin = AdminClient({"bootstrap.servers": common.KAFKA})
        http = httpx.Client(timeout=3)
        tick = 0
        while True:
            started = time.monotonic()
            try:
                if tick % 5 == 0:
                    self.slow = self._collect_slow(http)
                snap = {
                    "ready": True,
                    "generated_at": time.time(),
                    "served_by": common.INSTANCE,
                    **self._collect_db(),
                    "flow": self._collect_flow(http),
                    "kafka": self._collect_kafka(admin),
                    "simulator": self.sim_status,
                    "faults": self._fault_state(),
                    "fault_progress": self._fault_progress(),
                    **self.slow,
                }
                with self.lock:
                    snap["raw_recent"] = list(self.raw_recent)[:12]
                    snap["partition_map"] = self._partition_map()
                    self.snapshot = snap
            except Exception:
                log.exception("collector failed")
            tick += 1
            time.sleep(max(0.2, 2 - (time.monotonic() - started)))

    def _collect_db(self) -> dict:
        with collector_pool.connection() as conn:
            meta = conn.execute("""
                SELECT (SELECT value FROM platform_meta WHERE key = 'first_reading_at') AS first_reading_at,
                       pg_postmaster_start_time() AS pg_started,
                       (SELECT count(*) FROM alarms) AS alarms_total,
                       (SELECT count(*) FROM alarms
                         WHERE started_at > now() - interval '24 hours' OR cleared_at IS NULL) AS alarms_24h_total,
                       (SELECT json_object_agg(name, value) FROM platform_counters) AS counters""").fetchone()
            active = conn.execute("""
                SELECT id, site, mac, point, kind, started_at, trigger_value, threshold
                FROM alarms WHERE cleared_at IS NULL ORDER BY started_at DESC""").fetchall()
            history = conn.execute("""
                SELECT id, site, mac, point, kind, started_at, cleared_at, trigger_value, threshold, clear_reason
                FROM alarms WHERE started_at > now() - interval '24 hours' OR cleared_at IS NULL
                ORDER BY started_at DESC LIMIT 50""").fetchall()
        sites = all_sites()
        for a in active + history:
            a["site_name"] = sites[a["site"]].name if a["site"] in sites else a["site"]
            for k in ("started_at", "cleared_at"):
                if k in a:
                    a[k] = _iso(a[k])
        return {
            "platform": {
                "first_reading_at": _iso(meta["first_reading_at"]),
                "readings_total": (meta["counters"] or {}).get("readings", 0),
                "suspect_total": (meta["counters"] or {}).get("suspect", 0),
                "rejected_total": (meta["counters"] or {}).get("rejected", 0),
                "alarms_total": meta["alarms_total"],
                "sites": len(sites),
                "devices": sum(len(s.devices) for s in sites.values()),
            },
            "pg_started_at": meta["pg_started"].timestamp(),
            "alarms_active": active,
            "alarms_24h": history,  # 最多 50 筆
            "alarms_24h_total": meta["alarms_24h_total"],
        }

    @staticmethod
    def _prom(http: httpx.Client, expr: str, by: str | None = None) -> dict[str, float] | float:
        r = http.get(f"{PROM_URL}/api/v1/query", params={"query": expr}).json()["data"]["result"]
        if by is None:
            return float(r[0]["value"][1]) if r else 0.0
        return {x["metric"].get(by, ""): float(x["value"][1]) for x in r}

    def _collect_flow(self, http: httpx.Client) -> dict:
        p = self._prom
        rate = lambda m: f"sum by (service) (rate({m}[30s]))"
        try:
            return {
                "rates": {
                    "simulator": p(http, rate("hvac_sim_published_total"), "service"),
                    "bridge_in": p(http, rate("hvac_bridge_received_total"), "service"),
                    "bridge_out": p(http, rate("hvac_bridge_forwarded_total"), "service"),
                    "ingest": p(http, rate("hvac_ingest_messages_total"), "service"),
                    "written": p(http, rate("hvac_ingest_readings_written_total"), "service"),
                    "rejected": p(http, rate("hvac_ingest_rejected_total"), "service"),
                    "shadow": p(http, rate("hvac_shadow_messages_total"), "service"),
                    "scheduler": p(http, "sum by (service) (rate(hvac_scheduler_checks_total[1m]))", "service"),
                    "tap": p(http, rate("hvac_api_tap_messages_total"), "service"),
                },
                "up": p(http, "up", "service"),
                "started": p(http, "process_start_time_seconds", "service"),
                "mosquitto": {"uptime_s": _parse_seconds(self.mosquitto.get("uptime")),
                              "clients": self.mosquitto.get("$SYS/broker/clients/connected"),
                              "msgs_per_min": self.mosquitto.get("$SYS/broker/load/messages/received/1min")},
            }
        except Exception as e:
            log.warning("prometheus query failed: %s", e)
            return {}

    def _collect_slow(self, http: httpx.Client) -> dict:
        p = self._prom
        out: dict = {}
        try:
            out["quality_1h"] = {
                "written": p(http, "sum by (quality) (increase(hvac_ingest_readings_written_total[1h]))", "quality"),
                "suspect": p(http, "sum by (reason) (increase(hvac_ingest_suspect_total[1h]))", "reason"),
                "rejected": p(http, "sum by (reason) (increase(hvac_ingest_rejected_total[1h]))", "reason"),
            }
            out["shadow"] = {
                "description": CANDIDATE_DESCRIPTION,
                "compared_1h": p(http, "sum(increase(hvac_shadow_compared_total[1h]))"),
                "diffs_1h": p(http, "sum by (prod, candidate) (increase(hvac_shadow_diffs_total[1h]))", "candidate"),
            }
            end = time.time()
            r = http.get(f"{PROM_URL}/api/v1/query_range", params={
                "query": "sum(rate(hvac_ingest_messages_total[1m]))", "start": end - 3600, "end": end, "step": 60,
            }).json()["data"]["result"]
            out["throughput_1h"] = [[float(t), float(v)] for t, v in (r[0]["values"] if r else [])]
        except Exception as e:
            log.warning("prometheus slow query failed: %s", e)
        with collector_pool.connection() as conn:
            out["shadow_samples"] = [
                {**r, "ts": _iso(r["ts"])} for r in conn.execute(
                    "SELECT * FROM shadow_diffs ORDER BY ts DESC LIMIT 8").fetchall()]
        return out

    def _collect_kafka(self, admin: AdminClient) -> dict:
        try:
            parts = [TopicPartition(common.RAW_TOPIC, i) for i in range(common.RAW_PARTITIONS)]
            ends = admin.list_offsets({tp: OffsetSpec.latest() for tp in parts}, request_timeout=3)
            end = {tp.partition: f.result().offset for tp, f in ends.items()}
            groups = {}
            desc = admin.describe_consumer_groups(list(GROUPS), request_timeout=3)
            for g in GROUPS:
                d = desc[g].result()
                off = admin.list_consumer_group_offsets([ConsumerGroupTopicPartitions(g, parts)], request_timeout=3)
                committed = {tp.partition: tp.offset for tp in off[g].result().topic_partitions}
                owner = {}
                members = []
                for m in sorted(d.members, key=lambda m: m.client_id):
                    ps = sorted(tp.partition for tp in m.assignment.topic_partitions)
                    members.append({"client_id": m.client_id, "partitions": ps})
                    for pnum in ps:
                        owner[pnum] = m.client_id
                groups[g] = {
                    "state": str(d.state).split(".")[-1],
                    "members": members,
                    "partitions": [
                        {"partition": i, "owner": owner.get(i), "end_offset": end[i],
                         "committed": committed.get(i, -1),
                         "lag": end[i] - committed[i] if committed.get(i, -1) >= 0 else None}
                        for i in range(common.RAW_PARTITIONS)
                    ],
                }
            return {"ok": True, "topic": common.RAW_TOPIC, "groups": groups}
        except Exception as e:
            log.warning("kafka admin failed: %s", e)
            return {"ok": False, "error": str(e)}

    def _partition_map(self) -> list[dict]:
        """每個 partition 裡有哪些案場、哪些設備。

        partition 由 Kafka 依 key（案場 ID）的雜湊決定，這裡直接用 api-tap 實際收到的訊息回推，
        所以顯示的是「真的」落在哪裡。呼叫時已持有 self.lock。
        """
        sites = all_sites()
        parts: dict[int, list[dict]] = {i: [] for i in range(common.RAW_PARTITIONS)}
        for site_id, items in self.raw_by_site.items():
            if not items or site_id not in sites:
                continue
            cfg = sites[site_id]
            parts[items[0]["partition"]].append(
                {"site": site_id, "name": cfg.name, "macs": [d.mac for d in cfg.devices]})
        return [{"partition": p, "sites": sorted(v, key=lambda x: x["site"])} for p, v in parts.items()]

    def _fault_progress(self) -> dict:
        """進行中的故障，平台這端看到的進度：最新出水溫度、多久沒上報、Alarm 觸發了沒。"""
        faults = [f for f in self.sim_status.get("active_faults", []) if f["type"] in ("overheat", "comm_loss")]
        if not faults:
            return {}
        sites = all_sites()
        out = {}
        with collector_pool.connection() as conn:
            for f in faults:
                site = sites.get(f["site"])
                if site is None:
                    continue
                row = conn.execute("""
                    SELECT (SELECT extract(epoch FROM now() - last_seen) FROM device_last_seen WHERE mac = %(mac)s) AS silent_s,
                           (SELECT json_build_object('value', value, 'quality', quality, 'ts', ts)
                              FROM readings WHERE mac = %(mac)s AND point = 'chw_supply_temp'
                              ORDER BY ts DESC LIMIT 1) AS temp,
                           (SELECT started_at FROM alarms WHERE mac = %(mac)s AND cleared_at IS NULL
                              AND kind = %(kind)s ORDER BY started_at DESC LIMIT 1) AS alarm_at""",
                                   {"mac": f["mac"], "kind": "comm_loss" if f["type"] == "comm_loss" else "threshold_high"}).fetchone()
                high = next((t.high for t in site.alarm_thresholds if t.point == "chw_supply_temp"), None)
                out[f["id"]] = {
                    "silent_s": float(row["silent_s"]) if row["silent_s"] is not None else None,
                    "comm_loss_seconds": site.comm_loss_seconds,
                    "temp": row["temp"],
                    "high": high,
                    "alarm_at": _iso(row["alarm_at"]),
                }
        return out

    def _fault_state(self) -> dict:
        with collector_pool.connection() as conn:
            last = conn.execute(
                "SELECT requested_at, duration_s FROM fault_requests ORDER BY id DESC LIMIT 1").fetchone()
        available_at = 0.0
        if last:
            available_at = last["requested_at"].timestamp() + max(last["duration_s"], MANUAL_COOLDOWN_S)
        return {"available_at": available_at, "types": sorted(MANUAL_FAULTS), "duration_s": MANUAL_DURATION_S}


def _parse_seconds(text: str | None) -> float | None:
    try:
        return float(text.split()[0]) if text else None
    except ValueError:
        return None


live = Live()
mqtt_client: mqtt.Client | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global mqtt_client
    pool.open(wait=True, timeout=60)
    collector_pool.open(wait=True, timeout=60)
    mqtt_client = live.start_mqtt()
    threading.Thread(target=live.run_tap, daemon=True).start()
    threading.Thread(target=live.run_collector, daemon=True).start()
    yield
    pool.close()
    collector_pool.close()


app = FastAPI(title="hvac-mvp api", lifespan=lifespan)
app.mount("/metrics", make_asgi_app())


# ---- REST ---------------------------------------------------------------------------
# async：不進 threadpool。查詢端點塞滿 thread 時，Caddy 的健康檢查仍有回應
@app.get("/api/health")
async def health():
    return {"ok": True, "instance": common.INSTANCE}


@app.get("/api/snapshot")
async def snapshot():
    return live.snapshot


async def _sse(key: str, loader):
    while True:
        try:
            _, text = await cache.get(key, loader)
            yield f"data: {text}\n\n"
        except Exception as e:
            log.warning("stream %s load failed: %s", key, e)
            yield ": unavailable\n\n"  # SSE 註解：保持連線，下一輪再試
        await asyncio.sleep(STREAM_INTERVAL_S)


def _encoded(producer):
    """同一份資料只序列化一次，所有連線共用。"""
    def load() -> tuple[dict, str]:
        data = producer()
        return data, json.dumps(data, default=str)
    return load


@app.get("/api/stream")
async def stream():
    return LimitedSSE(_sse("snapshot", _encoded(lambda: live.snapshot)), streams)


@app.get("/api/sites")
def sites():
    with pool.connection() as conn:
        active = {r["site"]: r["n"] for r in conn.execute(
            "SELECT site, count(*) AS n FROM alarms WHERE cleared_at IS NULL GROUP BY site").fetchall()}
    return [{"site": s.site, "name": s.name, "template": s.template, "devices": len(s.devices),
             "active_alarms": active.get(s.site, 0)} for s in all_sites().values()]


def _site_or_404(site: str):
    cfg = all_sites().get(site)
    if cfg is None:
        raise HTTPException(404, "unknown site")
    return cfg


@app.get("/api/sites/{site}")
def site_detail(site: str):
    cfg = _site_or_404(site)
    return {
        "site": cfg.site, "name": cfg.name, "template": cfg.template,
        "yaml": site_yaml(site), "config": cfg.model_dump(),
        "points": {p: {"label": POINTS[p].label, "unit": POINTS[p].unit,
                       "source": m.source, "source_unit": UNIT_LABEL[m.unit]} for p, m in cfg.points.items()},
    }


def _site_live(site: str) -> dict:
    cfg = all_sites()[site]
    with pool.connection() as conn:
        latest = conn.execute("""
            SELECT DISTINCT ON (mac, point) mac, point, ts, value, quality, quality_reason, source_raw
            FROM readings WHERE site = %s AND ts > now() - interval '10 minutes'
            ORDER BY mac, point, ts DESC""", (site,)).fetchall()
        alarms = conn.execute("""
            SELECT id, mac, point, kind, started_at, cleared_at, trigger_value, threshold, clear_reason
            FROM alarms WHERE site = %s AND (cleared_at IS NULL OR started_at > now() - interval '24 hours')
            ORDER BY started_at DESC LIMIT 20""", (site,)).fetchall()
        seen = {r["mac"]: r["last_seen"] for r in conn.execute(
            "SELECT mac, last_seen FROM device_last_seen WHERE site = %s", (site,)).fetchall()}
    devices = {d.mac: {"mac": d.mac, "last_seen": _iso(seen.get(d.mac)), "points": {}} for d in cfg.devices}
    for r in latest:
        if r["mac"] in devices:
            devices[r["mac"]]["points"][r["point"]] = {**r, "ts": _iso(r["ts"])}
    with live.lock:
        raw = list(live.raw_by_site.get(site, []))[:10]
    for a in alarms:
        a["started_at"], a["cleared_at"] = _iso(a["started_at"]), _iso(a["cleared_at"])
    return {"generated_at": time.time(), "served_by": common.INSTANCE, "devices": list(devices.values()),
            "raw": raw, "alarms": alarms,
            "faults": [f for f in live.sim_status.get("active_faults", []) if f["site"] == site]}


@app.get("/api/sites/{site}/live")
async def site_live(site: str):
    _site_or_404(site)
    data, _ = await cache.get(f"site:{site}", _encoded(lambda: _site_live(site)))
    return data


@app.get("/api/sites/{site}/stream")
async def site_stream(site: str):
    _site_or_404(site)
    return LimitedSSE(_sse(f"site:{site}", _encoded(lambda: _site_live(site))), streams)


QUALITY_REASONS = {
    "suspect": {"spike", "stuck"},
    "rejected": {"bad_json", "missing_device_id", "unknown_device", "bad_timestamp", "future_timestamp",
                 "missing_value", "bad_value", "out_of_range", "unknown_site", "parse_error"},
}


@app.get("/api/quality/samples")
def quality_samples(kind: str, reason: str):
    """品質規則卡片點開後的資料：過去 1 小時被這條規則判到的最近 20 筆。"""
    if reason not in QUALITY_REASONS.get(kind, set()):
        raise HTTPException(400, "unknown kind or reason")
    with pool.connection() as conn:
        if kind == "suspect":
            rows = conn.execute("""
                SELECT ts, site, mac, point, value, quality_reason, source_raw FROM readings
                WHERE ts > now() - interval '1 hour' AND quality = 'suspect' AND quality_reason = %s
                ORDER BY ts DESC LIMIT 20""", (reason,)).fetchall()
            key = "ts"
        else:
            rows = conn.execute("""
                SELECT received_at, site, mac, point, reason, detail, payload FROM rejected_payloads
                WHERE received_at > now() - interval '1 hour' AND reason = %s
                ORDER BY received_at DESC LIMIT 20""", (reason,)).fetchall()
            key = "received_at"
    sites = all_sites()
    return [{**r, key: _iso(r[key]), "site_name": sites[r["site"]].name if r["site"] in sites else r["site"]}
            for r in rows]


@app.get("/api/sites/{site}/series")
def site_series(site: str, minutes: int = 60):
    _site_or_404(site)
    minutes = max(5, min(minutes, 24 * 60))
    with pool.connection() as conn:
        if minutes <= 180:
            rows = conn.execute("""
                SELECT mac, point, extract(epoch FROM ts) AS t, value, quality FROM readings
                WHERE site = %s AND point IN ('chw_supply_temp', 'power_kw') AND ts > now() - make_interval(mins => %s)
                ORDER BY ts""", (site, minutes)).fetchall()
        else:
            rows = conn.execute("""
                SELECT mac, point, extract(epoch FROM bucket) AS t, avg AS value, 'good' AS quality FROM readings_1m
                WHERE site = %s AND point IN ('chw_supply_temp', 'power_kw') AND bucket > now() - make_interval(mins => %s)
                ORDER BY bucket""", (site, minutes)).fetchall()
    series: dict[str, dict[str, list]] = {}
    for r in rows:
        series.setdefault(r["mac"], {}).setdefault(r["point"], []).append(
            [float(r["t"]), round(r["value"], 3), r["quality"]])
    return {"minutes": minutes, "series": series}


class FaultRequest(BaseModel):
    type: str
    site: str | None = None


# 公開網址上預設關閉：任何人都能打這支 API。要開就在 .env 設 FAULT_INJECTION=on
FAULT_INJECTION = os.environ.get("FAULT_INJECTION", "off") == "on"


@app.post("/api/faults")
def inject_fault(req: FaultRequest):
    if not FAULT_INJECTION:
        raise HTTPException(404, "fault injection is disabled")
    if req.type not in MANUAL_FAULTS:
        raise HTTPException(400, f"type must be one of {sorted(MANUAL_FAULTS)}")
    if req.site is not None:
        _site_or_404(req.site)
    fid = uuid.uuid4().hex[:8]
    with pool.connection() as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(4242)")  # 多個 api 實例共用同一個冷卻
        last = conn.execute(
            "SELECT extract(epoch FROM requested_at) AS t, duration_s FROM fault_requests ORDER BY id DESC LIMIT 1"
        ).fetchone()
        now = time.time()
        if last and now < float(last["t"]) + max(last["duration_s"], MANUAL_COOLDOWN_S):
            FAULT_REQUESTS.labels("cooldown").inc()
            retry = float(last["t"]) + max(last["duration_s"], MANUAL_COOLDOWN_S) - now
            raise HTTPException(429, {"message": "上一個手動故障仍在進行或冷卻中", "retry_after_s": round(retry)})
        conn.execute("INSERT INTO fault_requests (fault_type, site, duration_s) VALUES (%s, %s, %s)",
                     (req.type, req.site, MANUAL_DURATION_S))
    assert mqtt_client is not None
    mqtt_client.publish(common.FAULTS_TOPIC, json.dumps({
        "id": fid, "type": req.type, "site": req.site, "duration_s": MANUAL_DURATION_S, "source": "manual"}), qos=1)
    FAULT_REQUESTS.labels("accepted").inc()
    log.info("manual fault %s requested (site=%s)", req.type, req.site)
    return {"id": fid, "type": req.type, "site": req.site, "duration_s": MANUAL_DURATION_S}


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning")
