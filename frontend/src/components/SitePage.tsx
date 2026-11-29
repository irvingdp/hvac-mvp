import { useMemo, useState } from "react";
import { FAULT_LABEL, REASON_LABEL, SERIES, TEMPLATE_LABEL, fmtDuration, fmtTime, navigate, useFetch, useNow, useStream } from "../lib";
import type { Series, SiteDetail, SiteLive } from "../types";
import { LineChart, type LineSeries } from "./LineChart";
import { AlarmRow } from "./Overview";

/** 很輕量的 YAML 上色：key、註解 */
function YamlView({ text }: { text: string }) {
  return (
    <pre className="code">
      {text.split("\n").map((line, i) => {
        const comment = line.indexOf("#");
        const body = comment >= 0 ? line.slice(0, comment) : line;
        const m = body.match(/^(\s*-?\s*)([\w_]+)(:)(.*)$/);
        return (
          <span key={i} className={`ln ${/^\s*(source|unit|high|low|deadband):/.test(line) ? "hl" : ""}`}>
            {m ? <>{m[1]}<span className="k">{m[2]}</span>{m[3]}{m[4]}</> : body}
            {comment >= 0 && <span className="c">{line.slice(comment)}</span>}
            {line === "" ? "\u00a0" : null}
          </span>
        );
      })}
    </pre>
  );
}

function prettyJson(s: string) {
  try {
    return JSON.stringify(JSON.parse(s), null, 2);
  } catch {
    return s;
  }
}

export function SitePage({ site }: { site: string }) {
  const now = useNow();
  const detail = useFetch<SiteDetail>(`/api/sites/${site}`);
  const { data: live } = useStream<SiteLive>(`/api/sites/${site}/stream`, `/api/sites/${site}/live`);
  const [minutes, setMinutes] = useState(60);
  const series = useFetch<Series>(`/api/sites/${site}/series?minutes=${minutes}`, 10000);

  const th = detail?.config.alarm_thresholds.find((t) => t.point === "chw_supply_temp");
  const macs = detail ? Object.keys(series?.series ?? {}).sort() : [];
  const mkSeries = (point: string): LineSeries[] =>
    macs.map((mac, i) => ({ name: mac, color: SERIES[i % SERIES.length], points: series?.series[mac]?.[point] ?? [] }));
  const tempSeries = useMemo(() => mkSeries("chw_supply_temp"), [series, detail]); // eslint-disable-line
  const powerSeries = useMemo(() => mkSeries("power_kw"), [series, detail]); // eslint-disable-line

  if (!detail) return <div className="empty">載入案場設定…</div>;
  const alarms = live?.alarms ?? [];
  return (
    <>
      <button className="back" onClick={() => navigate("#/")}>← 總覽</button>
      <section className="site-head">
        <h1>{detail.name}</h1>
        <div className="meta">
          <span className="mono">{detail.site}</span>
          <span>{TEMPLATE_LABEL[detail.template] ?? detail.template}格式</span>
          <span className="mono">topic sites/{detail.site}/readings</span>
          <span>設備 ID 欄位 <code>{detail.config.device_id_field}</code></span>
          {th && <span>出水溫度 Alarm：&gt; {th.high} °C 或 &lt; {th.low} °C，deadband {th.deadband}，開機寬限 {th.startup_grace_minutes} 分鐘</span>}
        </div>
      </section>

      {(live?.faults ?? []).map((f) => (
        <div key={f.id} className="notice warn">
          模擬故障中（{f.source === "manual" ? "手動" : "自動劇本"}）：{FAULT_LABEL[f.type]} · <span className="mono">{f.mac}</span> · 剩 {fmtDuration(f.ends_at - now / 1000, true)}
        </div>
      ))}

      <div className="cols-3">
        <section className="panel">
          <div className="panel-head"><h2>案場設定</h2><span className="slide-ref">sites/{detail.site}.yaml · slide 06, 09</span></div>
          <p className="sub">這個案場和其他案場的差異全部寫在這裡。核心程式依照設定跑同一個工作流。</p>
          <YamlView text={detail.yaml} />
        </section>

        <section className="panel">
          <div className="panel-head"><h2>原始上報（即時）</h2><span className="slide-ref">slide 05</span></div>
          <p className="sub">這個案場自己的格式、自己的單位，由 api-tap 從 Kafka 讀出。</p>
          {(live?.raw ?? []).slice(0, 5).map((r) => (
            <div className="raw-item" key={`${r.partition}-${r.offset}`}>
              <div className="meta"><span>{fmtTime(r.received_at)}</span><span>partition {r.partition}</span><span>offset {r.offset}</span></div>
              <pre>{prettyJson(r.payload)}</pre>
            </div>
          ))}
          {!live?.raw?.length && <div className="empty">等待下一筆上報（每台設備每 10 秒一次）…</div>}
        </section>

        <section className="panel">
          <div className="panel-head"><h2>解析後：標準點位</h2><span className="slide-ref">slide 07</span></div>
          <p className="sub">不同案場，存進去長得一樣。每個值各自有品質。</p>
          <table className="readings">
            <thead><tr><th>標準點位</th><th style={{ textAlign: "right" }}>值</th><th>品質</th><th>← 原始資料</th></tr></thead>
            <tbody>
              {(live?.devices ?? []).map((d) => {
                const silent = d.last_seen ? (now - new Date(d.last_seen).getTime()) / 1000 : null;
                return [
                  <tr className="dev" key={d.mac}>
                    <td colSpan={4}>
                      {d.mac} · 最後上報 {silent != null ? `${fmtDuration(silent, true)}前` : "—"}
                      {silent != null && silent > 60 && <span className="badge rejected" style={{ marginLeft: 6 }}>沒有上報</span>}
                    </td>
                  </tr>,
                  ...Object.entries(detail.points).map(([p, meta]) => {
                    const r = d.points[p];
                    return (
                      <tr key={d.mac + p}>
                        <td>{meta.label} <span className="mono" style={{ color: "var(--text-tertiary)", fontSize: 11 }}>{p}</span></td>
                        <td className="v">{r ? (p === "run_status" ? (r.value ? "運轉" : "停機") : `${r.value.toFixed(p === "power_kw" ? 1 : 2)} ${meta.unit}`) : "—"}</td>
                        <td>{r && <span className={`badge ${r.quality}`}>{r.quality}{r.quality_reason ? `·${REASON_LABEL[r.quality_reason] ?? r.quality_reason}` : ""}</span>}</td>
                        <td className="src">{r?.source_raw ?? ""}</td>
                      </tr>
                    );
                  }),
                ];
              })}
            </tbody>
          </table>
        </section>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2>冰水出水溫度</h2>
          <div className="tabs" style={{ margin: 0 }}>
            {[30, 60, 360, 1440].map((m) => (
              <button key={m} className={`tab ${minutes === m ? "on" : ""}`} onClick={() => setMinutes(m)}>
                {m < 60 ? `${m} 分` : `${m / 60} 小時`}
              </button>
            ))}
          </div>
        </div>
        <p className="sub">虛線是這個案場自己的 Alarm 閾值；空心圈是 suspect 讀值（不參與 Alarm 判斷）。{minutes > 180 ? "超過 3 小時改用 1 分鐘聚合（只含 good）。" : ""}</p>
        <LineChart series={tempSeries} unit="°C" decimals={2}
          thresholds={th ? [
            ...(th.high != null ? [{ value: th.high, label: `high ${th.high}`, color: "var(--critical)" }] : []),
            ...(th.high != null && th.deadband ? [{ value: th.high - th.deadband, label: `低於 ${+(th.high - th.deadband).toFixed(2)} 才解除（deadband ${th.deadband}）`, color: "var(--text-tertiary)", labelInside: true }] : []),
            ...(th.low != null ? [{ value: th.low, label: `low ${th.low}`, color: "var(--series-1)" }] : []),
          ] : []} />
      </section>
      <div className="grid-2">
        <section className="panel">
          <h2>耗電</h2>
          <p className="sub">原始單位可能是 W 或 kW，這裡都已換成 kW。</p>
          <LineChart series={powerSeries} unit="kW" height={180} />
        </section>
        <section className="panel">
          <h2>這個案場的 Alarm</h2>
          <p className="sub">active 與最近 24 小時。</p>
          <div className="list">
            {alarms.length ? alarms.map((a) => <AlarmRow key={a.id} a={{ ...a, site: detail.site, site_name: detail.name }} now={now} />)
              : <div className="empty">沒有 Alarm</div>}
          </div>
        </section>
      </div>
    </>
  );
}
