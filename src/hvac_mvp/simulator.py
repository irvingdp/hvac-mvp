"""模擬 50 個案場的設備 IoT 上報。依各案場設定反向產生「該案場格式」的原始上報。

也負責故障注入（自動劇本與手動按鈕）與少量髒資料。它不碰資料庫：對平台而言，它就是一群設備。
"""

from __future__ import annotations

import json
import heapq
import math
import random
import threading
import time
import uuid
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import paho.mqtt.client as mqtt
from prometheus_client import Counter, Gauge

from . import common
from .config import SiteConfig, all_sites
from .points import from_canonical

log = common.setup("simulator")

PERIOD = 10.0  # 平均上報間隔；實際間隔隨整體負載與每台設備抖動變化
MIN_INTERVAL, MAX_INTERVAL = 5.0, 20.0  # 上限遠低於通訊中斷 60 秒
FAULT_INTERVAL = 2.0  # 被注入故障（仍在上報）的設備改成每 2 秒上報，demo 時不用等下一次上報
DIRTY_RATE = 0.005
MAX_TEMP_RATE = 0.075  # 每秒最多變化 0.075 °C（4.5 °C/min，低於跳點門檻 6 °C/min；ts 精確到毫秒，間隔短也不會放大）
AUTO_FAULT_EVERY = 5 * 60  # 自動劇本約每 5 分鐘注入一次故障（±1 分鐘）
RUN_CYCLE_EVERY = 45 * 60
STOP_DURATION = 5 * 60
OVERHEAT_MIN_RUNTIME = 11 * 60  # 開機寬限 10 分鐘之後才注入過熱
FAULT_DURATION = {"overheat": 240, "comm_loss": 240, "stuck": 1200, "spike": 180}
AUTO_WEIGHTS = {"overheat": 35, "comm_loss": 25, "stuck": 20, "spike": 20}

PUBLISHED = Counter("hvac_sim_published", "Raw payloads published")
DIRTY = Counter("hvac_sim_dirty", "Dirty payloads published", ["kind"])
FAULTS_STARTED = Counter("hvac_sim_faults_started", "Faults injected", ["type", "source"])
ACTIVE_FAULTS = Gauge("hvac_sim_active_faults", "Faults currently active")
DEVICES_RUNNING = Gauge("hvac_sim_devices_running", "Simulated devices currently running")


@dataclass
class Fault:
    id: str
    type: str
    source: str
    started_at: float
    ends_at: float
    frozen: float | None = None
    next_spike_at: float = 0.0


@dataclass
class Device:
    site: SiteConfig
    mac: str
    setpoint: float
    rated_kw: float
    phase: float
    temp: float
    run_since: float
    last_step_at: float | None = None
    slot_seq: int = 0  # 排程裡有效的那個 slot；被插隊時舊 slot 作廢
    running: bool = True
    stopped_until: float | None = None
    fault: Fault | None = None

    @property
    def high(self) -> float | None:
        for t in self.site.alarm_thresholds:
            if t.point == "chw_supply_temp":
                return t.high
        return None


@dataclass(order=True)
class _Slot:
    at: float
    seq: int
    device: Device = field(compare=False)


class Simulator:
    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        now = time.time()
        self.devices: list[Device] = []
        for site in all_sites().values():
            # 設備特性依 MAC 固定：simulator 重啟後曲線仍連續
            setpoint = round(random.Random(zlib.crc32(site.site.encode())).uniform(6.5, 7.5), 1)
            for d in site.devices:
                drng = random.Random(zlib.crc32(d.mac.encode()))
                self.devices.append(Device(
                    site=site, mac=d.mac, setpoint=setpoint, rated_kw=drng.uniform(250, 800),
                    phase=drng.uniform(0, 2 * math.pi), temp=setpoint,
                    run_since=now - self.rng.uniform(3600, 6 * 3600),
                ))
        self.lock = threading.Lock()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="simulator")
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.next_auto_fault = now + 120
        self.next_run_cycle = now + 300
        self.drift = 0.0
        self.kicked: list[Device] = []  # 剛被注入故障、要立刻上報的設備
        self.status_now = False

    # ---- MQTT ------------------------------------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code, properties):
        log.info("connected to mosquitto (%s)", reason_code)
        client.subscribe(common.FAULTS_TOPIC, qos=1)

    def _on_message(self, client, userdata, msg):
        try:
            req = json.loads(msg.payload)
            self.inject(req["type"], req.get("site"), int(req.get("duration_s", 180)),
                        req.get("source", "manual"), req.get("id"))
        except Exception:
            log.exception("bad fault request %r", msg.payload)

    # ---- 故障注入 -----------------------------------------------------------------
    def inject(self, ftype: str, site: str | None, duration_s: int, source: str, fid: str | None = None) -> Device | None:
        now = time.time()
        with self.lock:
            candidates = [d for d in self.devices if d.fault is None and d.running and (site is None or d.site.site == site)]
            if ftype == "overheat":
                candidates = [d for d in candidates if now - d.run_since >= OVERHEAT_MIN_RUNTIME and d.high is not None]
                if site is None:  # 隨機案場時挑離 high 最近的幾台，溫度要爬的距離短，Alarm 比較快出現
                    candidates = sorted(candidates, key=lambda d: d.high - d.temp)[:5]
            if not candidates:
                log.warning("no device available for %s fault (site=%s)", ftype, site)
                return None
            d = self.rng.choice(candidates)
            d.fault = Fault(fid or uuid.uuid4().hex[:8], ftype, source, now, now + duration_s,
                            frozen=round(d.temp, 2) if ftype == "stuck" else None, next_spike_at=now)
            self.kicked.append(d)
            self.status_now = True
        FAULTS_STARTED.labels(ftype, source).inc()
        log.info("fault %s on %s/%s for %ss (%s)", ftype, d.site.site, d.mac, duration_s, source)
        return d

    def _scenario(self, now: float) -> None:
        if now >= self.next_auto_fault:
            self.next_auto_fault = now + AUTO_FAULT_EVERY + self.rng.uniform(-60, 60)
            ftype = self.rng.choices(list(AUTO_WEIGHTS), weights=list(AUTO_WEIGHTS.values()))[0]
            self.inject(ftype, None, FAULT_DURATION[ftype], "auto")
        if now >= self.next_run_cycle:
            self.next_run_cycle = now + RUN_CYCLE_EVERY + self.rng.uniform(-300, 300)
            with self.lock:
                idle = [d for d in self.devices if d.running and d.fault is None]
                if idle:
                    d = self.rng.choice(idle)
                    d.running, d.stopped_until = False, now + STOP_DURATION
                    log.info("device %s/%s stopping for %ss", d.site.site, d.mac, STOP_DURATION)

    # ---- 一台設備的一次上報 --------------------------------------------------------
    def step(self, d: Device, now: float) -> bytes | None:
        with self.lock:
            f = d.fault
            if f and now >= f.ends_at:
                log.info("fault %s on %s/%s ended", f.type, d.site.site, d.mac)
                d.fault = f = None
            if not d.running and d.stopped_until and now >= d.stopped_until:
                d.running, d.run_since, d.stopped_until = True, now, None
                log.info("device %s/%s restarted (startup grace begins)", d.site.site, d.mac)

            if d.running:
                target = d.setpoint + 0.4 * math.sin(2 * math.pi * now / 3600 + d.phase)
                if f and f.type == "overheat" and d.high is not None:
                    target = d.high + 2.5
            else:
                target = 18.0
            dt = min(now - d.last_step_at, MAX_INTERVAL) if d.last_step_at else PERIOD
            d.last_step_at = now
            k = dt / PERIOD  # 溫度變化依實際經過時間縮放，間隔長短不影響曲線
            cap = MAX_TEMP_RATE * dt
            delta = (target - d.temp) * min(1.0, (0.3 if abs(target - d.temp) < 1 else 1.0) * k)
            # 雜訊也算進上限：每 2 秒上報時，爬升 + 雜訊仍低於跳點門檻
            d.temp += max(-cap, min(cap, delta + self.rng.gauss(0, 0.04 * math.sqrt(k))))

            temp = d.temp
            if f and f.type == "stuck":
                temp = f.frozen if f.frozen is not None else temp
            if f and f.type == "spike" and now >= f.next_spike_at:
                temp += 4.5
                f.next_spike_at = now + 30
            if d.running:
                load = 0.65 + 0.2 * math.sin(2 * math.pi * now / 86400 + d.phase)
                power = d.rated_kw * load + self.rng.gauss(0, 3)
            else:
                power = abs(self.rng.gauss(0.5, 0.2))
            if f and f.type == "stuck":
                power = round(d.rated_kw * 0.7, 1)
            if f and f.type == "comm_loss":
                return None

        canonical = {"chw_supply_temp": temp, "power_kw": power, "run_status": 1.0 if d.running else 0.0}
        return self._payload(d, now, canonical)

    def _payload(self, d: Device, now: float, canonical: dict[str, float]) -> bytes:
        site = d.site
        ts = datetime.fromtimestamp(now, timezone.utc)
        values = {m.source: from_canonical(canonical[p], m.unit) for p, m in site.points.items()}
        mac = d.mac
        if self.rng.random() < DIRTY_RATE:
            kind = self.rng.choice(["missing_value", "future_timestamp", "unit_mixup", "unknown_device"])
            DIRTY.labels(kind).inc()
            temp_map = site.points["chw_supply_temp"]
            if kind == "missing_value":
                values.pop(temp_map.source)
            elif kind == "future_timestamp":
                ts += timedelta(hours=2)  # 閘道時鐘偏移
            elif kind == "unit_mixup":  # °C 案場送了 °F 的數字，°F 案場送了 °C 的數字
                wrong = "degF" if temp_map.unit in ("degC", "degC_x10") else "degC"
                raw = from_canonical(canonical["chw_supply_temp"], wrong)
                values[temp_map.source] = int(raw * 10) if temp_map.unit == "degC_x10" else raw
            elif kind == "unknown_device":
                mac = "FFFF" + mac[4:]
        doc = {"ts": ts.isoformat(timespec="milliseconds").replace("+00:00", "Z"), site.device_id_field: mac, "values": values}
        return json.dumps(doc).encode()

    # ---- 主迴圈 -------------------------------------------------------------------
    def status(self) -> dict:
        now = time.time()
        with self.lock:
            faults = [
                {"id": d.fault.id, "type": d.fault.type, "source": d.fault.source, "site": d.site.site,
                 "site_name": d.site.name, "mac": d.mac,
                 "started_at": d.fault.started_at, "ends_at": d.fault.ends_at}
                for d in self.devices if d.fault
            ]
            running = sum(d.running for d in self.devices)
        ACTIVE_FAULTS.set(len(faults))
        DEVICES_RUNNING.set(running)
        return {"ts": now, "devices_total": len(self.devices), "devices_running": running,
                "active_faults": faults, "next_auto_fault_at": self.next_auto_fault}

    def load(self, now: float) -> float:
        """整體上報負載倍率（約 0.55–1.85）：兩個不同週期的波，加上緩慢的隨機漂移。"""
        self.drift = max(-0.25, min(0.25, self.drift + self.rng.gauss(0, 0.002)))
        return (1.2 + 0.35 * math.sin(2 * math.pi * now / 1200)
                + 0.2 * math.sin(2 * math.pi * now / 330 + 1.3) + self.drift)

    def next_interval(self, now: float) -> float:
        interval = PERIOD / self.load(now) * self.rng.uniform(0.75, 1.25)
        return max(MIN_INTERVAL, min(MAX_INTERVAL, interval))

    def run(self) -> None:
        self.client.connect_async(common.MQTT_HOST, common.MQTT_PORT)
        self.client.loop_start()
        now = time.time()
        heap = [_Slot(now + i * PERIOD / len(self.devices), i, d) for i, d in enumerate(self.devices)]
        for i, d in enumerate(self.devices):
            d.slot_seq = i
        heapq.heapify(heap)
        seq = len(heap)
        next_status = now
        log.info("simulating %d devices across %d sites", len(self.devices), len(all_sites()))
        while True:
            now = time.time()
            self._scenario(now)
            with self.lock:
                kicked, self.kicked = self.kicked, []
                status_now, self.status_now = self.status_now, False
            for d in kicked:  # 插隊：剛被注入故障的設備馬上上報一次
                seq += 1
                d.slot_seq = seq
                heapq.heappush(heap, _Slot(now, seq, d))
            if now >= next_status or status_now:
                self.client.publish(common.SIM_STATUS_TOPIC, json.dumps(self.status()), qos=1, retain=True)
                next_status = now + 2
            while heap and heap[0].at <= now:
                slot = heapq.heappop(heap)
                if slot.seq != slot.device.slot_seq:
                    continue  # 已被插隊取代的舊 slot
                payload = self.step(slot.device, now)
                if payload is not None and self.client.is_connected():
                    self.client.publish(f"sites/{slot.device.site.site}/readings", payload, qos=1)
                    PUBLISHED.inc()
                seq += 1
                slot.device.slot_seq = seq
                f = slot.device.fault
                interval = FAULT_INTERVAL if f and f.type != "comm_loss" else self.next_interval(now)
                heapq.heappush(heap, _Slot(now + interval, seq, slot.device))
            time.sleep(0.05)


def main() -> None:
    common.start_metrics()
    Simulator().run()
