import { useEffect, useState } from "react";

// ---- Cloudflare 人類驗證：通行 cookie 過期時，背景請求會被要求重新驗證 ----------------
// 被擋下的回應是 403 + `cf-mitigated: challenge`。背景請求沒辦法顯示驗證頁，所以重新整理整頁，
// 讓 Cloudflare 顯示驗證畫面；60 秒內又遇到就不再自動重整，改請使用者自己按（避免無限重整）。
const RELOAD_KEY = "hvac-challenge-reload-at";
const RELOAD_GUARD_MS = 60_000;
let reverifyNeeded = false;
const reverifyListeners = new Set<(v: boolean) => void>();

export function isChallenge(r: Response): boolean {
  return r.status === 403 && r.headers.get("cf-mitigated") === "challenge";
}

function handleChallenge(): void {
  const last = Number(sessionStorage.getItem(RELOAD_KEY) || 0);
  if (Date.now() - last > RELOAD_GUARD_MS) {
    sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
    window.location.reload();
    return;
  }
  if (!reverifyNeeded) {
    reverifyNeeded = true;
    reverifyListeners.forEach((f) => f(true));
  }
}

/** 所有 API 請求都走這裡：遇到 Cloudflare 驗證就處理，其他錯誤照常丟出 */
export async function apiFetch(url: string, init?: RequestInit): Promise<Response> {
  const r = await fetch(url, init);
  if (isChallenge(r)) {
    handleChallenge();
    throw new Error("cloudflare challenge");
  }
  return r;
}

/** 需要使用者手動重新驗證時為 true（自動重整已在 60 秒內用過一次） */
export function useReverifyNeeded(): boolean {
  const [v, setV] = useState(reverifyNeeded);
  useEffect(() => {
    reverifyListeners.add(setV);
    return () => { reverifyListeners.delete(setV); };
  }, []);
  return v;
}

/**
 * 即時資料：優先用 SSE；5 秒內收不到任何事件（例如 Cloudflare quick tunnel 不支援 SSE）就改成每 2 秒輪詢 pollUrl。
 * EventSource 遇到 HTTP 錯誤（例如 502）會直接關閉不重連，所以自己重連。
 */
export function useStream<T>(url: string | null, pollUrl?: string): { data: T | null; connected: boolean; mode: "sse" | "poll" } {
  const [data, setData] = useState<T | null>(null);
  const [connected, setConnected] = useState(false);
  const [mode, setMode] = useState<"sse" | "poll">("sse");
  useEffect(() => {
    if (!url) return;
    setData(null);
    let es: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let poll: ReturnType<typeof setInterval> | undefined;
    let closed = false;
    let gotEvent = false;
    let failures = 0; // 連續被關閉的次數；例如 api 的 SSE 額度用完（503）

    const startPolling = () => {
      if (poll) return;
      clearTimeout(retry);
      es?.close();
      setMode("poll");
      const load = () =>
        apiFetch(pollUrl!)
          .then((r) => (r.ok ? r.json() : Promise.reject()))
          .then((d) => { if (!closed) { setData(d); setConnected(true); } })
          .catch(() => setConnected(false));
      load();
      poll = setInterval(load, 2000);
    };
    const open = () => {
      es = new EventSource(url);
      es.onopen = () => setConnected(true);
      es.onmessage = (e) => {
        gotEvent = true;
        failures = 0;
        setConnected(true);
        setData(JSON.parse(e.data));
      };
      es.onerror = () => {
        setConnected(false);
        // EventSource 看不到狀態碼：探測一次，確認是不是 Cloudflare 要求重新驗證
        apiFetch("/api/health", { cache: "no-store" }).catch(() => {});
        if (es?.readyState === EventSource.CLOSED && !closed && !poll) {
          if (pollUrl && ++failures >= 3) startPolling();
          else retry = setTimeout(open, 2000);
        }
      };
    };
    open();
    const fallback = pollUrl ? setTimeout(() => { if (!gotEvent && !closed) startPolling(); }, 5000) : undefined;
    return () => {
      closed = true;
      clearTimeout(retry);
      clearTimeout(fallback);
      clearInterval(poll);
      es?.close();
    };
  }, [url, pollUrl]);
  return { data, connected, mode };
}

export function useFetch<T>(url: string | null, refreshMs = 0): T | null {
  const [data, setData] = useState<T | null>(null);
  useEffect(() => {
    if (!url) return;
    let alive = true;
    const load = () =>
      apiFetch(url)
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => alive && d && setData(d))
        .catch(() => {});
    load();
    const t = refreshMs ? setInterval(load, refreshMs) : undefined;
    return () => {
      alive = false;
      if (t) clearInterval(t);
    };
  }, [url, refreshMs]);
  return data;
}

/** 每秒重繪一次（倒數、經過時間） */
export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}

export function fmtDuration(seconds: number | null | undefined, short = false): string {
  if (seconds == null || !isFinite(seconds) || seconds < 0) return "—";
  const s = Math.floor(seconds);
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (short) {
    if (d) return `${d}天${h}時`;
    if (h) return `${h}時${m}分`;
    if (m) return `${m}分${sec}秒`;
    return `${sec}秒`;
  }
  const parts = [];
  if (d) parts.push(`${d} 天`);
  if (d || h) parts.push(`${h} 小時`);
  parts.push(`${m} 分`);
  parts.push(`${String(sec).padStart(2, "0")} 秒`);
  return parts.join(" ");
}

export const fmtInt = (n: number | null | undefined) =>
  n == null ? "—" : Math.round(n).toLocaleString("en-US");

export const fmtRate = (n: number | null | undefined) =>
  n == null ? "—" : n >= 100 ? n.toFixed(0) : n >= 10 ? n.toFixed(1) : n.toFixed(2);

export const fmtTime = (iso: string | number | null | undefined) => {
  if (iso == null) return "—";
  const d = typeof iso === "number" ? new Date(iso * 1000) : new Date(iso);
  return d.toLocaleTimeString("zh-TW", { hour12: false });
};

export const fmtDateTime = (iso: string | null | undefined) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return `${d.toLocaleDateString("zh-TW", { month: "2-digit", day: "2-digit" })} ${d.toLocaleTimeString("zh-TW", { hour12: false })}`;
};

export const sum = (o: Record<string, number> | undefined) =>
  Object.values(o ?? {}).reduce((a, b) => a + b, 0);

export const ALARM_KIND: Record<string, string> = {
  threshold_high: "出水溫度過高",
  threshold_low: "出水溫度過低",
  comm_loss: "通訊中斷",
};

export const FAULT_LABEL: Record<string, string> = {
  overheat: "過熱",
  spike: "跳點",
  stuck: "卡死",
  comm_loss: "通訊中斷",
};

export const REASON_LABEL: Record<string, string> = {
  spike: "跳點",
  stuck: "卡死",
  missing_value: "缺值",
  future_timestamp: "時間戳在未來",
  out_of_range: "超出物理範圍",
  unknown_device: "未知設備",
  missing_device_id: "缺設備 ID",
  bad_json: "JSON 格式錯誤",
  bad_timestamp: "時間戳格式錯誤",
  bad_value: "數值格式錯誤",
  unknown_site: "未知案場",
  parse_error: "解析失敗",
  device_stopped: "設備停機",
  back_in_range: "回到 deadband 內",
  reporting_again: "恢復上報",
};

export const TEMPLATE_LABEL: Record<string, string> = {
  hotel: "飯店",
  fab: "晶圓廠",
  mall: "購物中心",
  office: "辦公大樓",
};

/** 類別色：依固定順序指派，不循環（dataviz 參考色票，深色版） */
export const SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"];

export function navigate(hash: string) {
  window.location.hash = hash;
}
