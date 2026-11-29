import { useEffect, useMemo, useRef, useState } from "react";

export type LineSeries = { name: string; color: string; points: [number, number, string][] };
export type Threshold = { value: number; label: string; color: string; labelInside?: boolean };

const PAD = { l: 44, r: 92, t: 10, b: 22 };

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [w, setW] = useState(600);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

function niceTicks(min: number, max: number, n = 4) {
  const span = max - min || 1;
  const step0 = span / n;
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) ?? step0;
  const out = [];
  for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) out.push(+v.toFixed(6));
  return out;
}

export function LineChart({ series, thresholds = [], height = 220, unit, decimals = 1 }: {
  series: LineSeries[]; thresholds?: Threshold[]; height?: number; unit: string; decimals?: number;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);

  const { x0, x1, y0, y1 } = useMemo(() => {
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (const s of series) for (const [t, v] of s.points) {
      x0 = Math.min(x0, t); x1 = Math.max(x1, t); y0 = Math.min(y0, v); y1 = Math.max(y1, v);
    }
    for (const th of thresholds) { y0 = Math.min(y0, th.value); y1 = Math.max(y1, th.value); }
    if (!isFinite(x0)) { const now = Date.now() / 1000; x0 = now - 3600; x1 = now; y0 = 0; y1 = 1; }
    const pad = (y1 - y0) * 0.08 || 1;
    return { x0, x1: x1 === x0 ? x0 + 1 : x1, y0: y0 - pad, y1: y1 + pad };
  }, [series, thresholds]);

  const iw = Math.max(50, width - PAD.l - PAD.r);
  const ih = height - PAD.t - PAD.b;
  const sx = (t: number) => PAD.l + ((t - x0) / (x1 - x0)) * iw;
  const sy = (v: number) => PAD.t + (1 - (v - y0) / (y1 - y0)) * ih;
  const yTicks = niceTicks(y0, y1);
  const xTicks = Array.from({ length: 5 }, (_, i) => x0 + ((x1 - x0) * i) / 4);
  const fmtClock = (t: number) => new Date(t * 1000).toLocaleTimeString("zh-TW", { hour12: false, hour: "2-digit", minute: "2-digit" });

  const nearest = (s: LineSeries, t: number) => {
    let best: [number, number, string] | null = null;
    for (const p of s.points) if (!best || Math.abs(p[0] - t) < Math.abs(best[0] - t)) best = p;
    return best;
  };

  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    const rect = (e.target as SVGRectElement).getBoundingClientRect();
    const t = x0 + ((e.clientX - rect.left) / rect.width) * (x1 - x0);
    setHover(t);
  };

  const directLabels = series.length <= 4;
  return (
    <div className="chart" ref={ref}>
      {series.length > 1 && (
        <div className="chart-legend">
          {series.map((s) => <span key={s.name}><span className="sw" style={{ background: s.color }} />{s.name}</span>)}
          {series.some((s) => s.points.some((p) => p[2] === "suspect")) && (
            <span><span className="sw" style={{ background: "none", border: "1.5px solid var(--warning)", width: 8, height: 8, borderRadius: 4 }} />suspect 讀值</span>
          )}
        </div>
      )}
      <svg width={width} height={height} role="img" aria-label={`折線圖，單位 ${unit}`}>
        <g className="grid">
          {yTicks.map((v) => <line key={v} x1={PAD.l} x2={PAD.l + iw} y1={sy(v)} y2={sy(v)} />)}
        </g>
        <g className="axis">
          {yTicks.map((v) => <text key={v} x={PAD.l - 6} y={sy(v) + 3} textAnchor="end">{v}</text>)}
          {xTicks.map((t, i) => <text key={i} x={sx(t)} y={height - 6} textAnchor="middle">{fmtClock(t)}</text>)}
          <text x={4} y={PAD.t + 8}>{unit}</text>
        </g>
        {thresholds.map((th) => (
          <g key={th.label}>
            <line className="threshold" x1={PAD.l} x2={PAD.l + iw} y1={sy(th.value)} y2={sy(th.value)} stroke={th.color} />
            {th.labelInside
              ? <text className="threshold-label" x={PAD.l + 6} y={sy(th.value) + 12} fill={th.color}>{th.label}</text>
              : <text className="threshold-label" x={PAD.l + iw + 6} y={sy(th.value) + 3} fill={th.color}>{th.label}</text>}
          </g>
        ))}
        {series.map((s) => {
          const pts = s.points;
          if (!pts.length) return null;
          // 時間斷點超過 60 秒（例如通訊中斷）不連線
          let d = "";
          pts.forEach((p, i) => {
            const gap = i > 0 && p[0] - pts[i - 1][0] > 60;
            d += `${i === 0 || gap ? "M" : "L"}${sx(p[0]).toFixed(1)},${sy(p[1]).toFixed(1)}`;
          });
          const last = pts[pts.length - 1];
          return (
            <g key={s.name}>
              <path d={d} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" />
              {pts.filter((p) => p[2] === "suspect").map((p) => (
                <circle key={p[0]} cx={sx(p[0])} cy={sy(p[1])} r={4} fill="var(--surface-1)" stroke="var(--warning)" strokeWidth={1.5} />
              ))}
              {directLabels && !thresholds.length && (
                <text x={sx(last[0]) + 6} y={sy(last[1]) + 3} fontSize={10.5} fontFamily="var(--mono)" fill="var(--text-secondary)">
                  {s.name.slice(-4)}
                </text>
              )}
            </g>
          );
        })}
        {hover != null && (
          <line x1={sx(hover)} x2={sx(hover)} y1={PAD.t} y2={PAD.t + ih} stroke="var(--text-tertiary)" strokeWidth={1} />
        )}
        {hover != null && series.map((s) => {
          const p = nearest(s, hover);
          return p ? <circle key={s.name} cx={sx(p[0])} cy={sy(p[1])} r={4} fill={s.color} stroke="var(--surface-1)" strokeWidth={2} /> : null;
        })}
        <rect x={PAD.l} y={PAD.t} width={iw} height={ih} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      {hover != null && (
        <div className="tooltip" style={{ left: Math.min(sx(hover) + 12, width - 200), top: 24 }}>
          <div style={{ color: "var(--text-secondary)", marginBottom: 3 }}>
            {new Date(hover * 1000).toLocaleTimeString("zh-TW", { hour12: false })}
          </div>
          {series.map((s) => {
            const p = nearest(s, hover);
            return p ? (
              <div className="tt-row" key={s.name}>
                <span className="sw" style={{ background: s.color }} />
                <span style={{ color: "var(--text-secondary)" }}>{s.name}</span>
                <b>{p[1].toFixed(decimals)} {unit}</b>
                {p[2] === "suspect" && <span className="badge suspect">suspect</span>}
              </div>
            ) : null;
          })}
        </div>
      )}
    </div>
  );
}

/** 迷你趨勢圖（單一序列，無圖例） */
export function Sparkline({ points, height = 44, color = "var(--accent)" }: { points: [number, number][]; height?: number; color?: string }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  if (points.length < 2) return <div ref={ref} style={{ height }} />;
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y1 = Math.max(...ys) * 1.15 || 1;
  const sx = (t: number) => ((t - x0) / (x1 - x0)) * (width - 4) + 2;
  const sy = (v: number) => height - 2 - (v / y1) * (height - 6);
  const d = points.map((p, i) => `${i ? "L" : "M"}${sx(p[0]).toFixed(1)},${sy(p[1]).toFixed(1)}`).join("");
  return (
    <div ref={ref}>
      <svg width={width} height={height} aria-hidden>
        <path d={`${d}L${sx(x1)},${height}L${sx(x0)},${height}Z`} fill={color} opacity={0.12} />
        <path d={d} fill="none" stroke={color} strokeWidth={2} />
      </svg>
    </div>
  );
}
