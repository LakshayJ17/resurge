"use client";

import type { Usage } from "@/lib/types";

export const pct = (x: number | null) => (x === null ? "-" : `${Math.round(x * 100)}%`);
const dayLabel = (d: string) => new Date(`${d}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

/** A change against the previous period, as an arrow and words (never colour alone). `better` says which way is good. */
export function Delta({ now, before, unit = "", better = "up", digits = 0, scale = 1 }: {
  now: number | null; before: number | null; unit?: string; better?: "up" | "down"; digits?: number; scale?: number;
}) {
  if (now === null || before === null) return <span className="delta flat">no earlier data</span>;
  const diff = (now - before) * scale;
  const shown = Math.abs(diff).toFixed(digits);
  if (Number(shown) === 0) return <span className="delta flat">same as before</span>;
  const good = (diff > 0) === (better === "up");
  return (
    <span className={`delta ${good ? "good" : "bad"}`}>
      <span aria-hidden="true">{diff > 0 ? "▲" : "▼"}</span> {diff > 0 ? "up" : "down"} {shown}{unit}
    </span>
  );
}

export function Stat({ label, value, note, children }: { label: string; value: string; note?: string; children?: React.ReactNode }) {
  return (
    <div className="stat">
      <dt>{label}</dt>
      <dd>{value}{note && <span className="stat-note">{note}</span>}{children && <span className="stat-note">{children}</span>}</dd>
    </div>
  );
}

/** How much of something is used (today's analyses, a model's daily quota): a thin bar plus the numbers. */
export function Quota({ used, limit, label }: { used: number; limit: number | null; label: string }) {
  if (!limit) return <span className="small">{used}</span>;
  const share = Math.min(1, used / limit);
  return (
    <span className="quota" title={`${label}: ${used} of ${limit}`}>
      <span className="quota-track" aria-hidden="true"><span className={`quota-fill${share >= 0.85 ? " high" : ""}`} style={{ width: `${share * 100}%` }} /></span>
      <span className="small">{used} / {limit}{share >= 0.85 && <span className="sr-only"> (almost used up)</span>}</span>
    </span>
  );
}

/** Two series: finished (blue) and failed (red), stacked per UTC day, with a hover tooltip per day. */
export function DailyChart({ daily }: { daily: Usage["daily"] }) {
  const W = 720, H = 180, top = 12, bottom = 24, left = 28;
  const plotH = H - top - bottom;
  const max = Math.max(1, ...daily.map((d) => d.finished + d.failed));
  const step = max <= 4 ? 1 : Math.ceil(max / 4);
  const ticks = Array.from({ length: Math.floor(max / step) + 1 }, (_, i) => i * step);
  const yMax = ticks[ticks.length - 1] < max ? ticks[ticks.length - 1] + step : ticks[ticks.length - 1];
  const slot = (W - left) / daily.length;
  const bar = Math.max(2, Math.min(18, slot - (slot > 8 ? 4 : 2)));
  const every = daily.length > 45 ? 14 : 7;
  const y = (v: number) => top + plotH - (v / yMax) * plotH;
  return (
    <figure className="chart">
      <figcaption>
        <span className="chart-title">Analyses per day</span>
        <span className="legend">
          <span><i className="sw sw-1" aria-hidden="true" />Finished</span>
          <span><i className="sw sw-2" aria-hidden="true" />Failed</span>
        </span>
      </figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Analyses per day: see the table below">
        {(yMax === ticks[ticks.length - 1] ? ticks : [...ticks, yMax]).map((t) => (
          <g key={t}>
            <line x1={left} x2={W} y1={y(t)} y2={y(t)} className={t === 0 ? "axis" : "grid"} />
            <text x={left - 6} y={y(t) + 4} className="tick" textAnchor="end">{t}</text>
          </g>
        ))}
        {daily.map((d, i) => {
          const x = left + i * slot + (slot - bar) / 2;
          const fTop = y(d.finished), xTop = y(d.finished + d.failed);
          return (
            <g key={d.day} className="day">
              <title>{`${dayLabel(d.day)}: ${d.finished} finished, ${d.failed} failed`}</title>
              <rect x={left + i * slot} y={top} width={slot} height={plotH} className="hit" />
              {d.finished > 0 && <rect x={x} y={fTop} width={bar} height={y(0) - fTop} rx={Math.min(2, bar / 3)} className="s1" />}
              {d.failed > 0 && <rect x={x} y={xTop} width={bar} height={Math.max(1, fTop - xTop - 2)} rx={Math.min(2, bar / 3)} className="s2" />}
              {(daily.length - 1 - i) % every === 0 && ( /* today, then every week or two back: labels never collide */
                <text x={left + i * slot + slot / 2} y={H - 6} className="tick" textAnchor="middle">{dayLabel(d.day)}</text>
              )}
            </g>
          );
        })}
      </svg>
      <details className="more">
        <summary>Show as a table</summary>
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th>Day</th><th className="num">Finished</th><th className="num">Failed</th><th className="num">Average quality</th></tr></thead>
            <tbody>
              {daily.filter((d) => d.finished + d.failed > 0).map((d) => (
                <tr key={d.day}><th scope="row">{dayLabel(d.day)}</th><td className="num">{d.finished}</td><td className="num">{d.failed}</td>
                  <td className="num">{d.quality ?? "-"}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}

/** Average report quality per day (days without a finished analysis are skipped, not drawn as zero). */
export function QualityChart({ daily }: { daily: Usage["daily"] }) {
  const W = 720, H = 150, top = 14, bottom = 24, left = 28;
  const pts = daily.map((d, i) => ({ ...d, i })).filter((d) => d.quality !== null) as (Usage["daily"][number] & { i: number; quality: number })[];
  if (pts.length === 0) return null;
  const lo = Math.max(0, Math.floor((Math.min(...pts.map((p) => p.quality)) - 5) / 10) * 10);
  const hi = 100;
  const slot = (W - left) / daily.length;
  const x = (i: number) => left + i * slot + slot / 2;
  const y = (v: number) => top + (H - top - bottom) * (1 - (v - lo) / (hi - lo));
  const ticks = [lo, Math.round((lo + hi) / 2), hi];
  const line = pts.map((p, k) => `${k ? "L" : "M"}${x(p.i).toFixed(1)},${y(p.quality).toFixed(1)}`).join(" ");
  return (
    <figure className="chart">
      <figcaption><span className="chart-title">Average quality score per day</span><span className="small muted">out of 100</span></figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Average quality per day: also in the table under the chart above">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={left} x2={W} y1={y(t)} y2={y(t)} className={t === lo ? "axis" : "grid"} />
            <text x={left - 6} y={y(t) + 4} className="tick" textAnchor="end">{t}</text>
          </g>
        ))}
        {pts.length > 1 && <path d={line} className="qline" />}
        {pts.map((p) => (
          <g key={p.day} className="day">
            <title>{`${dayLabel(p.day)}: ${p.quality} / 100`}</title>
            <rect x={x(p.i) - slot / 2} y={top} width={slot} height={H - top - bottom} className="hit" />
            <circle cx={x(p.i)} cy={y(p.quality)} r={4} className="qdot" />
          </g>
        ))}
      </svg>
    </figure>
  );
}

/** One series of horizontal bars with the value written at the end (no legend needed: the title names it). */
export function Bars({ title, rows, series = 1, empty }: {
  title: string; rows: { label: string; value: number; series?: 1 | 2 }[]; series?: 1 | 2; empty: string;
}) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return (
    <figure className="chart">
      <figcaption><span className="chart-title">{title}</span></figcaption>
      {rows.length === 0 ? <p className="small muted">{empty}</p> : (
        <ul className="hbars">
          {rows.map((r) => (
            <li key={r.label} title={`${r.label}: ${r.value}`}>
              <span className="hbar-label">{r.label}</span>
              <span className="hbar-track">
                <span className={`hbar s${r.series ?? series}`} style={{ width: `${(r.value / max) * 100}%` }} />
              </span>
              <span className="hbar-value">{r.value}</span>
            </li>
          ))}
        </ul>
      )}
    </figure>
  );
}
