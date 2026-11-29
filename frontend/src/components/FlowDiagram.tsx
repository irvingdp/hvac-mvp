import { fmtDuration, fmtRate, useNow } from "../lib";
import type { Snapshot } from "../types";
import { InfoTip } from "./InfoTip";

type Box = { x: number; y: number; w: number; h: number };
type NodeDef = Box & {
  id: string;
  title: string;
  meta?: string;
  kind: "own" | "official" | "roadmap" | "obs";
  service?: string; // Prometheus service label
  uptime?: number | null;
  down?: boolean;
};

const H = 60;
const VB_W = 1576;
const VB_H = 480;

function edgePath(a: Box, b: Box, from: "r" | "b" | "t" = "r", to: "l" | "t" | "b" = "l") {
  const p1 = from === "r" ? [a.x + a.w, a.y + a.h / 2] : from === "b" ? [a.x + a.w / 2, a.y + a.h] : [a.x + a.w / 2, a.y];
  const p2 = to === "l" ? [b.x, b.y + b.h / 2] : to === "t" ? [b.x + b.w / 2, b.y] : [b.x + b.w / 2, b.y + b.h];
  if (from === "r" && to === "l") {
    const mx = (p1[0] + p2[0]) / 2;
    return { d: `M${p1[0]},${p1[1]} C${mx},${p1[1]} ${mx},${p2[1]} ${p2[0]},${p2[1]}`, mid: [mx, (p1[1] + p2[1]) / 2] };
  }
  return { d: `M${p1[0]},${p1[1]} L${p2[0]},${p2[1]}`, mid: [(p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2] };
}

function speed(rate: number) {
  return Math.max(0.35, 2.6 - Math.log10(rate + 1) * 1.2);
}

export function FlowDiagram({ snap }: { snap: Snapshot }) {
  const now = useNow() / 1000;
  const flow = snap.flow ?? ({} as Snapshot["flow"]);
  const rates = flow.rates ?? {};
  const started = flow.started ?? {};
  const up = flow.up ?? {};
  const r = (k: string, svc?: string) => {
    const m = rates[k] ?? {};
    return svc ? m[svc] ?? 0 : Object.values(m).reduce((a, b) => a + b, 0);
  };
  const uptimeOf = (svc: string) => (started[svc] ? now - started[svc] : null);
  const groups = snap.kafka?.groups ?? {};
  const partsOf = (group: string, client: string) =>
    groups[group]?.members.find((m) => m.client_id === client)?.partitions ?? [];
  const pLabel = (ps: number[]) => (ps.length ? ps.map((p) => `P${p}`).join(" ") : "未分配");

  const own = (id: string, title: string, b: Box, meta?: string): NodeDef => ({
    id, title, ...b, kind: "own", service: id, meta, uptime: uptimeOf(id), down: up[id] === 0,
  });

  const N = {
    sim: own("simulator", "simulator", { x: 16, y: 150, w: 146, h: H },
      `${snap.simulator?.devices_running ?? "—"}/${snap.simulator?.devices_total ?? "—"} 設備運轉`),
    mosq: { id: "mosquitto", title: "Mosquitto", x: 232, y: 150, w: 130, h: H, kind: "official",
      meta: "MQTT · QoS 1", uptime: flow.mosquitto?.uptime_s ?? null } as NodeDef,
    bridge: own("mqtt-bridge", "mqtt-bridge", { x: 432, y: 150, w: 136, h: H }, "單一實例 · 原樣轉送"),
    kafka: { id: "kafka", title: "Kafka", x: 640, y: 116, w: 150, h: 128, kind: "official",
      meta: `topic ${snap.kafka?.topic ?? "raw"} · 6 partitions`, down: snap.kafka && !snap.kafka.ok } as NodeDef,
    ia: own("ingest-a", "ingest-a", { x: 860, y: 50, w: 140, h: H }, pLabel(partsOf("ingest", "ingest-a"))),
    ib: own("ingest-b", "ingest-b", { x: 860, y: 150, w: 140, h: H }, pLabel(partsOf("ingest", "ingest-b"))),
    ic: own("ingest-c", "ingest-c", { x: 860, y: 250, w: 140, h: H }, pLabel(partsOf("ingest", "ingest-c"))),
    sa: own("shadow-a", "shadow-a", { x: 860, y: 340, w: 140, h: H }, pLabel(partsOf("ingest-shadow", "shadow-a"))),
    sb: own("shadow-b", "shadow-b", { x: 860, y: 406, w: 140, h: H }, pLabel(partsOf("ingest-shadow", "shadow-b"))),
    tsdb: { id: "timescaledb", title: "TimescaleDB", x: 1080, y: 136, w: 150, h: 88, kind: "official",
      meta: "批次 COPY · 去重", uptime: snap.pg_started_at ? now - snap.pg_started_at : null } as NodeDef,
    sched: own("scheduler", "scheduler", { x: 1080, y: 290, w: 120, h: H }, "通訊中斷 · 每 10 秒"),
    s3: { id: "s3", title: "S3", x: 640, y: 310, w: 150, h: H, kind: "roadmap", meta: "Kafka 分層儲存 · roadmap" } as NodeDef,
    ai: { id: "ai-optimizer", title: "AI optimizer", x: 1080, y: 400, w: 170, h: H, kind: "roadmap",
      meta: "預測負載 → 功率上限" } as NodeDef,
    apia: own("api-a", "api-a", { x: 1290, y: 96, w: 120, h: H }, `tap ${fmtRate(r("tap", "api-a"))}/s`),
    apib: own("api-b", "api-b", { x: 1290, y: 196, w: 120, h: H }, `tap ${fmtRate(r("tap", "api-b"))}/s`),
    caddy: { id: "caddy", title: "Caddy", x: 1450, y: 96, w: 110, h: H, kind: "official", meta: "負載平衡",
      uptime: uptimeOf("caddy"), down: up["caddy"] === 0 } as NodeDef,
    cf: { id: "cloudflared", title: "cloudflared", x: 1450, y: 196, w: 110, h: H, kind: "official", meta: "→ 網際網路",
      uptime: uptimeOf("cloudflared"), down: up["cloudflared"] === 0 } as NodeDef,
    prom: { id: "prometheus", title: "Prometheus", x: 1290, y: 340, w: 270, h: H, kind: "obs",
      meta: "抓取每個服務的 /metrics · 每 5 秒", uptime: uptimeOf("prometheus") } as NodeDef,
  };

  type E = { a: NodeDef; b: NodeDef; rate?: number; unit?: string; style?: "live" | "roadmap" | "static" | "obs";
    from?: "r" | "b" | "t"; to?: "l" | "t" | "b"; label?: string };
  const edges: E[] = [
    { a: N.sim, b: N.mosq, rate: r("simulator"), unit: "msg/s" },
    { a: N.mosq, b: N.bridge, rate: r("bridge_in"), unit: "msg/s" },
    { a: N.bridge, b: N.kafka, rate: r("bridge_out"), unit: "msg/s" },
    { a: N.kafka, b: N.ia, rate: r("ingest", "ingest-a") },
    { a: N.kafka, b: N.ib, rate: r("ingest", "ingest-b") },
    { a: N.kafka, b: N.ic, rate: r("ingest", "ingest-c") },
    { a: N.kafka, b: N.sa, rate: r("shadow", "shadow-a") },
    { a: N.kafka, b: N.sb, rate: r("shadow", "shadow-b") },
    { a: N.ia, b: N.tsdb, rate: r("written", "ingest-a"), unit: "列/s" },
    { a: N.ib, b: N.tsdb, rate: r("written", "ingest-b"), unit: "列/s" },
    { a: N.ic, b: N.tsdb, rate: r("written", "ingest-c"), unit: "列/s" },
    { a: N.sched, b: N.tsdb, style: "static", from: "t", to: "b" },
    { a: N.tsdb, b: N.apia, style: "static", label: "查詢" },
    { a: N.tsdb, b: N.apib, style: "static" },
    { a: N.apia, b: N.caddy, style: "static" },
    { a: N.apib, b: N.caddy, style: "static" },
    { a: N.caddy, b: N.cf, style: "static", from: "b", to: "t" },
    { a: N.kafka, b: N.s3, style: "roadmap", from: "b", to: "t" },
  ];

  const nodes = Object.values(N);
  return (
    <div className="flow">
      <div style={{ position: "relative" }}>
      {/* 疊在 SVG 上的說明圖示（位置以 viewBox 座標換成百分比） */}
      <span style={{ position: "absolute", left: `${((N.bridge.x + N.bridge.w - 50) / VB_W) * 100}%`,
        top: `${((N.bridge.y + 4) / VB_H) * 100}%`, zIndex: 2 }}>
        <InfoTip title="為什麼用案場 ID 當 key？">
          <p>mqtt-bridge 收到 IoT 上報後，以案場 ID（siteId，取自 MQTT topic <code>sites/&lt;siteId&gt;/readings</code>）當 key 送進 Kafka，保證同一案場的訊息一定送到同一個 partition。</p>
          <p>Kafka 的設計會保證同一個 partition 內訊息的先後順序，所以同一案場的讀值會依序被處理。</p>
        </InfoTip>
      </span>
      <span style={{ position: "absolute", left: `${((N.ai.x + N.ai.w - 26) / VB_W) * 100}%`,
        top: `${((N.ai.y + 4) / VB_H) * 100}%`, zIndex: 2 }}>
        <InfoTip title="AI optimizer 怎麼決定（roadmap）" align="right">
          <p><b style={{ display: "inline", fontSize: 12 }}>看什麼：</b>每台設備過去 1 小時的負載、冰水出水溫度、運轉狀態，加上一天中的時段。</p>
          <p><b style={{ display: "inline", fontSize: 12 }}>模型：</b>輕量預測模型（指數平滑或線性回歸），預測未來 15 分鐘的負載與出水溫度。</p>
          <p><b style={{ display: "inline", fontSize: 12 }}>輸出：</b>每台設備的建議功率上限。</p>
        </InfoTip>
      </span>
      <svg viewBox={`0 0 ${VB_W} ${VB_H}`} role="img" aria-label="資料流架構圖：各容器與即時流量">
        <text className="zone-label" x={16} y={130}>設備端</text>
        <text className="zone-label" x={232} y={130}>接入</text>
        <text className="zone-label" x={860} y={36}>consumer group「ingest」</text>
        <text className="zone-label" x={860} y={330}>consumer group「ingest-shadow」</text>
        <text className="zone-label" x={1290} y={80}>對外</text>

        {/* Downstream（雲端 → 設備）的控制指令（roadmap）：從 api 回到設備；設備 → 雲端的上報是 upstream */}
        <path className="edge-roadmap" d="M1350,96 L1350,18 L89,18 L89,150" />
        <text className="edge-label" x={700} y={13} textAnchor="middle" style={{ fill: "var(--text-tertiary)" }}>
          Downstream · Control Command（roadmap）
        </text>

        {/* AI optimizer（roadmap）：讀歷史讀值 → 建議指令交給 api → 接上方的 Downstream 控制指令 */}
        <path className="edge-roadmap" d="M1218,224 L1218,400" />
        <text className="edge-label" x={1210} y={382} textAnchor="end" style={{ fill: "var(--text-tertiary)" }}>
          ↑ 讀過去 1 小時讀值
        </text>
        <path className="edge-roadmap" d="M1250,430 L1270,430 L1270,280 L1350,280 L1350,256" />
        <text className="edge-label" x={1278} y={300} style={{ fill: "var(--text-tertiary)" }}>
          建議指令
        </text>

        {edges.map((e, i) => {
          const { d, mid } = edgePath(e.a, e.b, e.from, e.to);
          if (e.style === "roadmap") return <path key={i} className="edge-roadmap" d={d} />;
          const live = e.style !== "static" && (e.rate ?? 0) > 0.01;
          return (
            <g key={i}>
              <path className="edge" d={d} />
              {live && <path className="edge-live" d={d} style={{ animationDuration: `${speed(e.rate!)}s` }} />}
              {e.rate !== undefined && e.unit && (
                <text className={`edge-label ${live ? "hot" : ""}`} x={mid[0]} y={mid[1] - 7} textAnchor="middle">
                  {fmtRate(e.rate)} {e.unit}
                </text>
              )}
              {e.label && <text className="edge-label" x={mid[0]} y={mid[1] - 6} textAnchor="middle">{e.label}</text>}
            </g>
          );
        })}
        <path className="edge-obs" d="M1425,340 L1425,256" />

        {nodes.map((n) => (
          <g key={n.id} className={`node ${n.kind === "own" ? "own" : ""} ${n.kind === "roadmap" ? "roadmap" : ""} ${n.down ? "down" : ""}`}
            transform={`translate(${n.x},${n.y})`}>
            <rect width={n.w} height={n.h} rx={8} style={n.kind === "obs" ? { stroke: "#4a3f63" } : undefined} />
            {n.kind !== "roadmap" && (
              <circle cx={n.w - 12} cy={14} r={4}
                fill={n.down ? "var(--critical)" : n.kind === "own" ? "var(--accent)" : "var(--series-1)"} />
            )}
            <text className="title" x={10} y={20}>{n.title}</text>
            {n.meta && <text className="meta" x={10} y={37}>{n.meta}</text>}
            {n.kind !== "roadmap" && (
              <text className="meta" x={10} y={n.h - 8} style={{ fill: "var(--text-tertiary)" }}>
                {n.down ? "停止" : n.uptime != null ? `up ${fmtDuration(n.uptime, true)}` : n.id === "kafka" ? "健康" : ""}
              </text>
            )}
          </g>
        ))}
        {/* Kafka 內畫 6 個 partition */}
        {Array.from({ length: 6 }, (_, i) => {
          const lag = groups["ingest"]?.partitions[i]?.lag;
          return (
            <g key={i} transform={`translate(${N.kafka.x + 10 + (i % 3) * 45},${N.kafka.y + 46 + Math.floor(i / 3) * 30})`}>
              <rect width={41} height={26} rx={4} fill="#2b2d30" stroke={lag && lag > 50 ? "var(--warning)" : "none"} />
              <text x={20.5} y={17} textAnchor="middle" className="meta" style={{ fill: "var(--text-primary)" }}>P{i}</text>
            </g>
          );
        })}
      </svg>
      </div>
      <div className="legend">
        <span><i style={{ borderColor: "var(--accent)" }} />即時流量（每 5 秒取樣，30 秒平均）</span>
        <span><span className="dot" style={{ background: "var(--accent)" }} /> 同一個 hvac-mvp image</span>
        <span><span className="dot" style={{ background: "var(--series-1)" }} /> 官方 image</span>
        <span><i style={{ borderColor: "var(--roadmap)", borderTopStyle: "dashed" }} />roadmap</span>
        <span><i style={{ borderColor: "#4a3f63", borderTopStyle: "dotted" }} />觀測</span>
      </div>
    </div>
  );
}
