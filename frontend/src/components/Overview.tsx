import { useState } from "react";
import {
  ALARM_KIND, FAULT_LABEL, REASON_LABEL, SERIES, fmtDateTime, fmtDuration, fmtInt, fmtRate, fmtTime, navigate, sum, useFetch, useNow,
} from "../lib";
import type { Alarm, Fault, FaultProgress, QualitySample, SiteSummary, Snapshot } from "../types";
import { FlowDiagram } from "./FlowDiagram";
import { InfoTip } from "./InfoTip";
import { Sparkline } from "./LineChart";

export function Overview({ snap }: { snap: Snapshot }) {
  return (
    <>
      <Hero snap={snap} />
      <section className="panel">
        <div className="panel-head">
          <h2>容器與資料流</h2>
          <span className="slide-ref">slide 03</span>
        </div>
        <p className="sub">每個方塊是一個正在跑的容器；線上的數字是即時流量，來自各服務自己暴露的 Prometheus 指標。</p>
        <FlowDiagram snap={snap} />
      </section>
      <div className="grid-2">
        <AlarmPanel snap={snap} />
        <FaultPanel snap={snap} />
      </div>
      <div className="grid-2">
        <LiveFeed snap={snap} />
        <PartitionPanel snap={snap} />
      </div>
      <div className="grid-2">
        <QualityPanel snap={snap} />
        <ShadowPanel snap={snap} />
      </div>
      <SiteGrid snap={snap} />
    </>
  );
}

function Hero({ snap }: { snap: Snapshot }) {
  const now = useNow();
  const p = snap.platform;
  const since = p.first_reading_at ? new Date(p.first_reading_at) : null;
  const ingestRate = sum(snap.flow?.rates?.ingest);
  return (
    <section className="hero">
      <div className="panel uptime">
        <div className="label">平台已連續運行</div>
        <div className="value">{since ? fmtDuration((now - since.getTime()) / 1000) : "等待第一筆讀值…"}</div>
        <div className="since">自 {since ? since.toLocaleString("zh-TW", { hour12: false }) : "—"} 第一筆讀值入庫起算，重新部署不歸零</div>
      </div>
      <div className="panel stat">
        <div className="label">累計處理讀值</div>
        <div className="value">{fmtInt(p.readings_total)}</div>
        <div className="hint">suspect {fmtInt(p.suspect_total)} · 拒收 {fmtInt(p.rejected_total)}</div>
      </div>
      <div className="panel stat">
        <div className="label">累計觸發 Alarm</div>
        <div className="value">{fmtInt(p.alarms_total)}</div>
        <div className="hint">目前 active {snap.alarms_active.length} 個</div>
      </div>
      <div className="panel stat">
        <div className="label">案場 / 設備</div>
        <div className="value">{p.sites} <span style={{ color: "var(--text-tertiary)", fontSize: 18 }}>/</span> {p.devices}</div>
        <div className="hint">一份程式碼，{p.sites} 份案場設定</div>
      </div>
      <div className="panel stat">
        <div className="label">ingest 吞吐量</div>
        <div className="value">{fmtRate(ingestRate)} <span style={{ fontSize: 13, color: "var(--text-secondary)" }}>msg/s</span></div>
        <Sparkline points={snap.throughput_1h ?? []} height={30} />
        <div className="hint">過去 1 小時</div>
      </div>
    </section>
  );
}

export function AlarmRow({ a, now }: { a: Alarm; now: number }) {
  const active = !a.cleared_at;
  const start = new Date(a.started_at).getTime();
  const end = a.cleared_at ? new Date(a.cleared_at).getTime() : now;
  const detail = a.kind === "comm_loss"
    ? `超過 ${a.threshold ?? 60} 秒沒有上報`
    : `${a.trigger_value?.toFixed(1)} °C ${a.kind === "threshold_high" ? ">" : "<"} ${a.threshold} °C`;
  return (
    <div className="row alarm-row clickable" onClick={() => navigate(`#/sites/${a.site}`)}>
      <span className={`status-icon ${active ? "critical" : "cleared"}`} aria-label={active ? "active" : "cleared"}>
        {active ? "!" : "✓"}
      </span>
      <div>
        <div className="what">{ALARM_KIND[a.kind]} {active && <span className="badge active">active</span>}</div>
        <div className="where">{a.site_name ?? a.site} · <span className="mono">{a.mac}</span></div>
      </div>
      <div className="where mono">{detail}{a.clear_reason ? ` · ${REASON_LABEL[a.clear_reason] ?? a.clear_reason}` : ""}</div>
      <div className="when">
        {fmtDateTime(a.started_at)}<br />
        {active ? "持續" : "歷時"} {fmtDuration((end - start) / 1000, true)}
      </div>
    </div>
  );
}

function AlarmPanel({ snap }: { snap: Snapshot }) {
  const now = useNow();
  const [tab, setTab] = useState<"active" | "24h">("active");
  const list = tab === "active" ? snap.alarms_active : snap.alarms_24h;
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Alarm</h2>
        <span className="slide-ref">slide 09</span>
      </div>
      <p className="sub">Threshold Alarm 由擁有該案場 partition 的 ingest 判斷；通訊中斷由 scheduler 判斷。生命週期 active → cleared。</p>
      {/* 數值與 sites/*.yaml、alarms.py、scheduler.py 一致；閾值每個案場不同，這裡寫範圍 */}
      <div className="rule-cards auto" style={{ marginBottom: 8 }}>
        <div className="rule-card">
          <b>出水溫度過高</b>
          <small>冷凍水溫高於案場的 high（9–11 °C）觸發；降到 high − deadband 以下才解除</small>
        </div>
        <div className="rule-card">
          <b>出水溫度過低</b>
          <small>冷凍水溫低於案場的 low（4–5 °C）觸發；回升到 low + deadband 以上才解除</small>
        </div>
        <div className="rule-card">
          <b>通訊中斷</b>
          <small>設備超過 60 秒沒上報觸發（scheduler 每 10 秒檢查）；恢復上報就解除</small>
        </div>
      </div>
      <p className="sub" style={{ marginTop: 0 }}>
        不觸發的情況：suspect 讀值不判斷；設備停機中或開機 10 分鐘內不觸發溫度 Alarm，停機時已觸發的會解除；超過一半設備同時沒上報視為平台停擺，不觸發通訊中斷。
      </p>
      <div className="tabs">
        <button className={`tab ${tab === "active" ? "on" : ""}`} onClick={() => setTab("active")}>目前 active（{snap.alarms_active.length}）</button>
        <button className={`tab ${tab === "24h" ? "on" : ""}`} onClick={() => setTab("24h")}>最近 24 小時（{snap.alarms_24h_total ?? snap.alarms_24h.length}）</button>
      </div>
      <div className="list">
        {list.length ? list.slice(0, 10).map((a) => <AlarmRow key={a.id} a={a} now={now} />) : (
          <div className="empty">{tab === "active" ? "目前沒有 active Alarm。simulator 約每 5 分鐘會自動讓一台設備出狀況。" : "最近 24 小時沒有 Alarm"}</div>
        )}
      </div>
      {(() => {
        const total = tab === "active" ? snap.alarms_active.length : (snap.alarms_24h_total ?? list.length);
        return total > 10 ? <p className="sub" style={{ marginTop: 6, marginBottom: 0 }}>列出最近 10 筆，共 {fmtInt(total)} 筆</p> : null;
      })()}
    </section>
  );
}

// 手動故障注入的按鈕先從前端拿掉；後端的 POST /api/faults 預設也關閉（FAULT_INJECTION）
function FaultPanel({ snap }: { snap: Snapshot }) {
  const now = useNow() / 1000;
  const faults = snap.simulator?.active_faults ?? [];
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>模擬故障</h2>
        <span className="slide-ref">只作用在模擬設備</span>
      </div>
      <p className="sub">simulator 會自動讓設備出狀況，異常資料走完整條 pipeline，Alarm 由真實流程觸發。</p>
      <h2 style={{ marginTop: 14, fontSize: 13 }}>進行中的故障</h2>
      <div className="list" style={{ marginTop: 6 }}>
        {faults.length ? faults.map((f) => (
          <div key={f.id} className="row fault-card clickable" onClick={() => navigate(`#/sites/${f.site}`)}>
            <div className="fault-row">
              <span className={`badge ${f.source === "manual" ? "suspect" : "neutral"}`}>{f.source === "manual" ? "手動" : "自動劇本"}</span>
              <div>{FAULT_LABEL[f.type]} · {f.site_name} <span className="mono" style={{ color: "var(--text-secondary)" }}>{f.mac}</span></div>
              <div className="mono" style={{ color: "var(--text-secondary)", fontSize: 12 }}>剩 {fmtDuration(f.ends_at - now, true)}</div>
            </div>
            <FaultProgressLine f={f} p={snap.fault_progress?.[f.id]} now={now} age={now - snap.generated_at} />
          </div>
        )) : <div className="empty">沒有進行中的故障</div>}
      </div>
      {snap.simulator?.next_auto_fault_at && (
        <p className="sub" style={{ marginTop: 8, marginBottom: 0 }}>
          自動劇本：約每 5 分鐘一次，下一次約 {fmtDuration(snap.simulator.next_auto_fault_at - now, true)} 後
        </p>
      )}
    </section>
  );
}

/** 故障進行中，平台這端看到的進度：離 Alarm 還差多少 */
function FaultProgressLine({ f, p, now, age }: { f: Fault; p?: FaultProgress; now: number; age: number }) {
  if (f.type !== "overheat" && f.type !== "comm_loss") return null;
  const since = Math.max(0, Math.floor(now - f.started_at));
  if (!p) return <div className="fault-progress"><span className="hint">注入 {since} 秒 · 等待平台收到資料…</span></div>;
  if (p.alarm_at) {
    const after = Math.max(0, Math.round(new Date(p.alarm_at).getTime() / 1000 - f.started_at));
    return (
      <div className="fault-progress">
        <span className="badge active">Alarm</span>
        <span>{f.type === "overheat" ? "Threshold Alarm" : "通訊中斷 Alarm"} 已觸發 · 注入後 {after} 秒</span>
      </div>
    );
  }
  let ratio = 0;
  let text = "";
  if (f.type === "overheat") {
    const t = p.temp?.value;
    if (t == null || p.high == null) return null;
    ratio = (t - (p.high - 4)) / 4;  // 進度條從 high − 4 °C 畫到 high
    text = `出水溫度 ${t.toFixed(1)} °C → high ${p.high.toFixed(1)} °C${p.temp?.quality === "suspect" ? "（這筆被判為 suspect，不觸發）" : ""}`;
  } else {
    const silent = (p.silent_s ?? 0) + Math.max(0, age);
    ratio = silent / p.comm_loss_seconds;
    text = `已 ${Math.floor(silent)} 秒沒上報 → ${p.comm_loss_seconds} 秒觸發（scheduler 每 10 秒檢查）`;
  }
  return (
    <div className="fault-progress">
      <div className="bar-track" style={{ flex: "0 0 120px" }}>
        <div className="bar-fill" style={{ width: `${Math.min(100, Math.max(3, ratio * 100))}%`, background: "var(--warning)" }} />
      </div>
      <span>{text} · 注入 {since} 秒</span>
    </div>
  );
}

function LiveFeed({ snap }: { snap: Snapshot }) {
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>最近的上報</h2>
        <span className="slide-ref">slide 05</span>
      </div>
      <div className="feed">
        {snap.raw_recent.map((r) => (
          <div key={`${r.partition}-${r.offset}`} className="feed-row">
            <span className="t">{fmtTime(r.received_at)}</span>
            <span className="s" onClick={() => navigate(`#/sites/${r.site}`)}>{r.site}</span>
            <span className="p">P{r.partition}</span>
            <span className="j">{r.payload}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

const GROUP_STATE: Record<string, [string, string]> = {
  STABLE: ["穩定", "partition 已分配完成，每個實例都在正常消費"],
  PREPARING_REBALANCING: ["重新分配中", "有實例加入或離開，正在重新分配 partition（rebalance）"],
  COMPLETING_REBALANCING: ["重新分配中", "新的分配已決定，正在發給各實例"],
  EMPTY: ["沒有實例", "group 還在，但目前沒有任何實例在消費"],
  DEAD: ["已移除", "group 已不存在"],
};

const OWNER_COLOR = (client: string | null, members: string[]) =>
  client ? SERIES[members.indexOf(client) % SERIES.length] : "var(--text-tertiary)";

function PartitionPanel({ snap }: { snap: Snapshot }) {
  const groups = snap.kafka?.groups;
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>
          Kafka 怎麼分工
          <InfoTip title="為什麼要切 partition？">
            <p>Kafka 的設計是同一個 group 裡，一個 partition 只給一個 consumer 讀，所以切多少個 partition，決定了最多能水平擴展到幾個實例平行處理。</p>
          </InfoTip>
        </h2>
        <span className="slide-ref">slide 04</span>
      </div>
      <p className="sub">topic raw 以案場 ID 為 key：同一案場永遠進同一個 partition，由組內同一個實例依序處理。</p>
      {!groups ? <div className="empty">Kafka 狀態讀取中…</div> : Object.entries(groups).map(([name, g]) => {
        const members = g.members.map((m) => m.client_id);
        return (
          <div className="group" key={name}>
            <div className="group-title">
              <span>
                consumer group「{name}」
                {name === "ingest" && (
                  <InfoTip title="為什麼要有 consumer group？">
                    <p><b style={{ display: "inline", fontSize: 12 }}>組內分工：</b>同一個 group 裡，一個 partition 只會交給一個實例。三個 ingest 實例各分到兩個 partition，合起來剛好讀完整個 topic 的 6 個 partition，不會重複處理。有實例掛掉，Kafka 自動把它的 partition 分給其他人（rebalance）。</p>
                    <p><b style={{ display: "inline", fontSize: 12 }}>組間獨立：</b>不同 group 各自完整讀一份同樣的資料，各自記錄讀到哪（offset）。所以 ingest 寫資料庫、ingest-shadow 驗證新版規則、api-tap 給畫面顯示原始上報，三件事同時進行、互不影響。</p>
                    <p><b style={{ display: "inline", fontSize: 12 }}>未處理訊息：</b>Kafka 稱為 lag，是這個 group 在某個 partition 上還沒處理完的訊息數。ingest 每 1 秒批次寫入一次，所以平常會有十幾筆；持續變大表示處理跟不上。</p>
                  </InfoTip>
                )}
              </span>
              <span title={`${GROUP_STATE[g.state]?.[1] ?? g.state}\n每個實例是一個 consumer，這裡各自跑在一個容器裡（${members.join("、") || "無"}）`}
                style={{ cursor: "help" }}>
                {GROUP_STATE[g.state]?.[0] ?? g.state} · {members.length} 個實例
              </span>
            </div>
            <div className="partitions">
              {g.partitions.map((p) => (
                <div key={p.partition} className="pcell" style={{ ["--c" as string]: OWNER_COLOR(p.owner, members) }}>
                  <div className="p">P{p.partition}</div>
                  <div className="o">{p.owner ?? "未分配"}</div>
                  <div className={`l ${p.lag != null && p.lag > 50 ? "lagging" : ""}`}>未處理訊息 {p.lag ?? "—"}</div>
                </div>
              ))}
            </div>
            <div className="members">
              {g.members.map((m) => (
                <span key={m.client_id} style={{ ["--c" as string]: OWNER_COLOR(m.client_id, members) }}>
                  {m.client_id}
                </span>
              ))}
            </div>
          </div>
        );
      })}
      <PartitionMap snap={snap} />
      <p className="sub" style={{ marginTop: 10, marginBottom: 0 }}>
        <code>docker compose stop ingest-b</code>，約 15 秒後 P2、P3 會重新分配給其他實例（rebalance）。
      </p>
    </section>
  );
}

function PartitionMap({ snap }: { snap: Snapshot }) {
  const [showMacs, setShowMacs] = useState(false);
  const pm = snap.partition_map ?? [];
  const ingest = snap.kafka?.groups?.ingest;
  const members = ingest?.members.map((m) => m.client_id) ?? [];
  if (!pm.length) return null;
  return (
    <div className="group" style={{ marginTop: 14 }}>
      <div className="group-title">
        <span>
          每個 partition 裡的案場與設備
          <InfoTip title="案場怎麼分到 partition？">
            <p>mqtt-bridge 送進 Kafka 時以案場 ID 為 key，Kafka 對 key 做雜湊再取 partition 數的餘數，所以同一個案場的所有設備一定在同一個 partition。</p>
            <p>這裡顯示的是 api 實際從 Kafka 收到的訊息回推的結果，不是另外算出來的。案場數不會剛好平均，這是雜湊分配的正常現象。</p>
          </InfoTip>
        </span>
        <button className="tab" style={{ padding: "1px 8px" }} onClick={() => setShowMacs(!showMacs)}>
          {showMacs ? "隱藏" : "顯示"}設備 MAC
        </button>
      </div>
      <div className="pmap">
        {pm.map((p) => {
          const owner = ingest?.partitions.find((x) => x.partition === p.partition)?.owner ?? null;
          const devices = p.sites.reduce((n, s) => n + s.macs.length, 0);
          return (
            <div key={p.partition} className="pmap-col">
              <div className="pmap-head" style={{ ["--c" as string]: OWNER_COLOR(owner, members) }}>
                <b>P{p.partition}</b><br />
                <span className="nowrap">→ {owner ?? "未分配"}</span><br />
                <span className="nowrap">{p.sites.length} 案場 · {devices} 台</span>
              </div>
              {p.sites.map((s) => (
                <div key={s.site} className="pmap-site" title={`${s.name}（${s.site}）\n${s.macs.join("\n")}`}
                  onClick={() => navigate(`#/sites/${s.site}`)}>
                  {s.name}<span className="cnt">{s.macs.length}</span>
                  {showMacs && s.macs.map((m) => <span key={m} className="pmap-mac">{m}</span>)}
                </div>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Bars({ data, color, total }: { data: Record<string, number>; color: string; total: number }) {
  const rows = Object.entries(data).filter(([, v]) => v >= 0.5).sort((a, b) => b[1] - a[1]);
  if (!rows.length) return <div className="empty">過去 1 小時沒有</div>;
  const max = Math.max(...rows.map((r) => r[1]));
  return (
    <div className="bars">
      {rows.map(([k, v]) => (
        <div className="bar-row" key={k} title={`${REASON_LABEL[k] ?? k}：${fmtInt(v)}（${((v / total) * 100).toFixed(2)}%）`}>
          <span>{REASON_LABEL[k] ?? k}</span>
          <div className="bar-track"><div className="bar-fill" style={{ width: `${(v / max) * 100}%`, background: color }} /></div>
          <span className="n">{fmtInt(v)}</span>
        </div>
      ))}
    </div>
  );
}

// 判定規則：數值與 points.py、quality.py（PRODUCTION_RULES）、normalize.py 一致
const SUSPECT_RULES: [string, string][] = [
  ["spike", "每分鐘變化超過門檻（冷凍水溫 6 °C/min、功率 600 kW/min）；連續 3 筆都跳就接受為新水準"],
  ["stuck", "冷凍水溫或功率連續 15 分鐘數值完全不變"],
];
const REJECT_RULES: [string, string][] = [
  ["bad_json", "整份上報無法解析成 JSON"],
  ["missing_device_id", "缺少案場設定指定的設備 ID 欄位"],
  ["unknown_device", "設備 ID 不在案場設定裡"],
  ["bad_timestamp", "時間戳無法解析"],
  ["future_timestamp", "時間戳比收到時間快超過 60 秒"],
  ["missing_value", "點位沒有值（只拒收該點位）"],
  ["bad_value", "數值無法換算成標準單位（只拒收該點位）"],
  ["out_of_range", "換算後超出物理範圍，例如冷凍水溫 0–30 °C（只拒收該點位）"],
];

type QualityKind = "suspect" | "rejected";

function RuleGroup({ title, kind, rules, counts, selected, onSelect }: {
  title: string; kind: QualityKind; rules: [string, string][]; counts: Record<string, number>;
  selected: string | null; onSelect: (reason: string | null) => void;
}) {
  return (
    <div style={{ marginTop: 12 }}>
      <div className="label" style={{ marginBottom: 6 }}><span className={`badge ${kind}`}>{kind}</span> {title}</div>
      <div className="rule-cards auto">
        {rules.map(([reason, desc]) => {
          const n = counts[reason] ?? 0;
          const on = selected === reason;
          return (
            <button key={reason} type="button" className={`rule-card clickable ${on ? "on" : ""}`} aria-pressed={on}
              onClick={() => onSelect(on ? null : reason)}>
              <div className="rule-top"><b>{REASON_LABEL[reason] ?? reason}</b><span className={n ? "" : "zero"}>{fmtInt(n)}</span></div>
              <small>{desc}</small>
            </button>
          );
        })}
      </div>
      {selected && <QualitySamples key={`${kind}:${selected}`} kind={kind} reason={selected} />}
    </div>
  );
}

/** 點開規則卡片：過去 1 小時被這條規則判到的最近 20 筆 */
function QualitySamples({ kind, reason }: { kind: QualityKind; reason: string }) {
  const rows = useFetch<QualitySample[]>(`/api/quality/samples?kind=${kind}&reason=${reason}`, 10000);
  return (
    <div className="samples">
      <div className="samples-head">
        <b>{REASON_LABEL[reason] ?? reason}</b>
        <span>{rows ? `過去 1 小時最近 ${rows.length} 筆` : "讀取中…"}</span>
      </div>
      {rows && !rows.length && <div className="empty">過去 1 小時沒有</div>}
      {rows && rows.length > 0 && (
        <div className="list">
          {rows.map((r, i) => (
            <div key={i} className="row sample-row">
              <div className="sample-meta">
                <span className="mono">{fmtTime((r.ts ?? r.received_at)!)}</span>
                <a onClick={() => navigate(`#/sites/${r.site}`)}>{r.site_name}</a>
                {r.mac && <span className="mono">{r.mac}</span>}
                {r.point && <span className="mono">{r.point}</span>}
                {kind === "suspect"
                  ? <span>值 <b className="mono">{r.value?.toFixed(2)}</b>{r.source_raw ? ` · 原始 ${r.source_raw}` : ""}</span>
                  : r.detail && <span>{r.detail}</span>}
              </div>
              {kind === "rejected" && r.payload && <code className="sample-payload">{r.payload}</code>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function QualityPanel({ snap }: { snap: Snapshot }) {
  const q = snap.quality_1h;
  const good = q?.written?.good ?? 0;
  const suspect = q?.written?.suspect ?? 0;
  const rejected = sum(q?.rejected);
  const total = good + suspect + rejected || 1;
  const [picked, setPicked] = useState<{ kind: QualityKind; reason: string } | null>(null);
  const pick = (kind: QualityKind) => (reason: string | null) => setPicked(reason ? { kind, reason } : null);
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>每筆讀值都判定品質</h2>
        <span className="slide-ref">slide 08</span>
      </div>
      <p className="sub">過去 1 小時。沒有一筆被默默丟掉：suspect 保留並標記原因，拒收的整份原始上報另存一張表。</p>
      <div className="kv">
        <span><span className="badge good">good</span> <b>{fmtInt(good)}</b></span>
        <span><span className="badge suspect">suspect</span> <b>{fmtInt(suspect)}</b></span>
        <span><span className="badge rejected">rejected</span> <b>{fmtInt(rejected)}</b></span>
      </div>
      <div className="quality-split" role="img" aria-label={`good ${good}，suspect ${suspect}，rejected ${rejected}`}>
        <div style={{ flex: good / total, background: "var(--good)" }} />
        <div style={{ flex: Math.max(suspect / total, suspect ? 0.004 : 0), background: "var(--warning)" }} />
        <div style={{ flex: Math.max(rejected / total, rejected ? 0.004 : 0), background: "var(--critical)" }} />
      </div>
      <div className="grid-2" style={{ gap: 14, marginTop: 12 }}>
        <div><div className="label" style={{ marginBottom: 6 }}>suspect 原因</div><Bars data={q?.suspect ?? {}} color="var(--warning)" total={total} /></div>
        <div><div className="label" style={{ marginBottom: 6 }}>拒收原因</div><Bars data={q?.rejected ?? {}} color="var(--critical)" total={total} /></div>
      </div>
      <p className="sub" style={{ marginTop: 12, marginBottom: 0 }}>點規則卡片，看過去 1 小時被它判到的資料。</p>
      <RuleGroup title="保留讀值並標記原因" kind="suspect" rules={SUSPECT_RULES} counts={q?.suspect ?? {}}
        selected={picked?.kind === "suspect" ? picked.reason : null} onSelect={pick("suspect")} />
      <RuleGroup title="拒收，原始上報另存拒收表" kind="rejected" rules={REJECT_RULES} counts={q?.rejected ?? {}}
        selected={picked?.kind === "rejected" ? picked.reason : null} onSelect={pick("rejected")} />
    </section>
  );
}

function ShadowPanel({ snap }: { snap: Snapshot }) {
  const s = snap.shadow;
  const diffs = sum(s?.diffs_1h);
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Shadow 比對：上線前先用真實流量驗證</h2>
        <span className="slide-ref">slide 04 · live debug</span>
      </div>
      <p className="sub" style={{ marginBottom: 6 }}>consumer group「ingest-shadow」讀同一批原始上報。<br />用候選版品質規則：</p>
      {/* 數值與 quality.py 的 PRODUCTION_RULES / CANDIDATE_RULES 一致 */}
      <div className="rule-cards">
        <div className="rule-card"><b>跳點門檻</b><span>6 → 4 °C/min</span><small>溫度每分鐘變化超過門檻視為跳點</small></div>
        <div className="rule-card"><b>卡死判定</b><span>15 → 10 分鐘</span><small>讀值連續不變超過這段時間視為卡死</small></div>
      </div>
      <p className="sub" style={{ marginTop: 0 }}>只比對、不寫入讀值。</p>
      <div className="kv" style={{ marginBottom: 10 }}>
        <span>過去 1 小時比對 <b>{fmtInt(s?.compared_1h)}</b> 筆</span>
        <span>結果不同 <b>{fmtInt(diffs)}</b> 筆{s?.compared_1h ? `（${((diffs / s.compared_1h) * 100).toFixed(3)}%）` : ""}</span>
      </div>
      <div className="list">
        {(snap.shadow_samples ?? []).slice(0, 6).map((d, i) => (
          <div key={i} className="row" style={{ gridTemplateColumns: "70px minmax(0,1fr) auto", fontSize: 12 }}>
            <span className="mono" style={{ color: "var(--text-tertiary)" }}>{fmtTime(d.ts)}</span>
            <span className="clickable" onClick={() => navigate(`#/sites/${d.site}`)}>
              {d.site} <span className="mono" style={{ color: "var(--text-secondary)" }}>{d.mac} {d.point} = {d.value.toFixed(2)}</span>
            </span>
            <span>
              <span className={`badge ${d.prod_quality}`}>正式 {d.prod_quality}</span> → <span className={`badge ${d.candidate_quality}`}>候選 {d.candidate_quality}{d.candidate_reason ? `·${REASON_LABEL[d.candidate_reason] ?? d.candidate_reason}` : ""}</span>
            </span>
          </div>
        ))}
        {!snap.shadow_samples?.length && <div className="empty">目前兩版結果完全一致</div>}
      </div>
    </section>
  );
}

function SiteGrid({ snap }: { snap: Snapshot }) {
  const sites = useFetch<SiteSummary[]>("/api/sites", 10000);
  const active = new Set(snap.alarms_active.map((a) => a.site));
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{sites?.length ?? 50} 個案場</h2>
        <span className="slide-ref">slide 02 · 差異是資料，不是程式</span>
      </div>
      <p className="sub">點一個案場：看它的案場設定、它格式的原始上報，以及解析後落到同一組標準點位的讀值。</p>
      <div className="site-grid">
        {sites?.map((s) => (
          <div key={s.site} className={`site-tile ${active.has(s.site) ? "alarm" : ""}`} onClick={() => navigate(`#/sites/${s.site}`)}>
            <div className="n">{s.name}</div>
            <div className="m">{s.site} · {s.devices} 台{active.has(s.site) ? " · Alarm" : ""}</div>
          </div>
        ))}
      </div>
    </section>
  );
}
