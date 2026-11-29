import { useEffect, useState } from "react";
import { Overview } from "./components/Overview";
import { SitePage } from "./components/SitePage";
import { InfoTip } from "./components/InfoTip";
import { navigate, useReverifyNeeded, useStream } from "./lib";
import type { Snapshot } from "./types";

const REPO = "https://github.com/irvingdp/hvac-mvp";
const SLIDES = "https://irvingdp.github.io/hvac-mvp/";

const TOTAL_CONTAINERS = 16; // docker compose 常駐的容器數（migrate 跑完就結束，不算）

/** 正在跑的容器數：Prometheus 抓得到的 13 個，加上 Kafka、Mosquitto、TimescaleDB 各自的健康狀態 */
function runningContainers(snap: Snapshot | null): number | null {
  if (!snap?.flow) return null;
  const scraped = Object.values(snap.flow.up ?? {}).filter((v) => v === 1).length;
  return scraped + (snap.kafka?.ok ? 1 : 0) + (snap.flow.mosquitto?.uptime_s != null ? 1 : 0) + (snap.pg_started_at ? 1 : 0);
}

function useHash() {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const on = () => { setHash(window.location.hash); window.scrollTo(0, 0); };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash;
}

export function App() {
  const hash = useHash();
  const { data: snap, connected, mode } = useStream<Snapshot>("/api/stream", "/api/snapshot");
  const reverify = useReverifyNeeded();
  const site = hash.match(/^#\/sites\/([\w-]+)/)?.[1];

  return (
    <>
      <header className="topbar">
        <a className="brand" onClick={() => navigate("#/")}>
          {(() => {
            // 綠：16 個都在跑；黃：有容器停了；紅：連不上 api
            const n = runningContainers(snap);
            const health = !connected || n == null ? "down" : n >= TOTAL_CONTAINERS ? "ok" : "degraded";
            const tip = health === "ok" ? "全部容器運行中" : health === "degraded" ? "有容器沒在跑" : "連不上後端";
            return <span className={`live ${health}`} title={tip}><i />LIVE</span>;
          })()}
          <b>多案場空調 IoT 平台</b>
          <span className="stack">
            {(() => {
              const n = runningContainers(snap);
              return n == null ? `${TOTAL_CONTAINERS} 個容器` : `${n}/${TOTAL_CONTAINERS} 個容器運行中`;
            })()} · Kafka · TimescaleDB · MQTT
          </span>
        </a>
        <div className="spacer" />
        <a href={SLIDES} target="_blank" rel="noreferrer" style={{ color: "var(--text-secondary)", fontSize: 13 }}>slide</a>
        <a href={REPO} target="_blank" rel="noreferrer" style={{ color: "var(--text-secondary)", fontSize: 13 }}>GitHub</a>
        {reverify && (
          <button className="tab" onClick={() => window.location.reload()} title="Cloudflare 要求重新驗證是否為人類">
            需要重新驗證 · 重新整理
          </button>
        )}
        <span className="conn">
          <span className={`dot ${connected ? "good" : "bad"}`} />
          {connected ? `即時${mode === "poll" ? "（輪詢）" : ""} · ${snap?.served_by ?? ""}` : "重新連線中…"}
        <InfoTip title="即時更新：SSE 與輪詢" align="right">
          <p><b style={{ display: "inline", fontSize: 12 }}>SSE（Server-Sent Events）：</b>瀏覽器開一條 HTTP 連線不關，api 每 2 秒主動推一份最新快照。單向推送就夠用，不需要 WebSocket；斷線時瀏覽器會自動重連。</p>
          <p><b style={{ display: "inline", fontSize: 12 }}>輪詢：</b>有些 proxy（例如 Cloudflare quick tunnel）會把串流緩衝住。前端 5 秒沒收到資料，就改成每 2 秒呼叫一次 <code>/api/snapshot</code>，這時顯示「即時（輪詢）」。</p>
          <p>後面的 api-a / api-b 是這份資料由哪個 api 實例送出；Caddy 把連線分給兩個實例，停掉其中一個，畫面會自動接到另一個。</p>
        </InfoTip>
        </span>
      </header>
      <main>
        {site ? <SitePage site={site} /> : snap?.ready ? <Overview snap={snap} /> : <div className="empty">連線到 api…</div>}
      </main>
      <footer>
        公開唯讀 demo · 資料全部來自模擬設備 · <a href={REPO}>原始碼</a>
      </footer>
    </>
  );
}
