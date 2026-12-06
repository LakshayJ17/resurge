"use client";

import Link from "next/link";
import { DEPTH_NAME, when } from "@/lib/format";
import type { Usage } from "@/lib/types";

const pct = (x: number | null) => (x === null ? "-" : `${Math.round(x * 100)}%`);
const dayLabel = (d: string) => new Date(`${d}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="stat">
      <dt>{label}</dt>
      <dd>{value}{note && <span className="stat-note">{note}</span>}</dd>
    </div>
  );
}

/** Two series: finished (blue) and failed (red), stacked per UTC day, with a hover tooltip per day. */
function DailyChart({ daily }: { daily: Usage["daily"] }) {
  const W = 720, H = 180, top = 12, bottom = 24, left = 28;
  const plotH = H - top - bottom;
  const max = Math.max(1, ...daily.map((d) => d.finished + d.failed));
  const step = max <= 4 ? 1 : Math.ceil(max / 4);
  const ticks = Array.from({ length: Math.floor(max / step) + 1 }, (_, i) => i * step);
  const yMax = ticks[ticks.length - 1] < max ? ticks[ticks.length - 1] + step : ticks[ticks.length - 1];
  const slot = (W - left) / daily.length;
  const bar = Math.max(4, slot - 6);
  const y = (v: number) => top + plotH - (v / yMax) * plotH;
  return (
    <figure className="chart">
      <figcaption>
        <span className="chart-title">Analyses per day, last 30 days</span>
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
              {d.finished > 0 && <rect x={x} y={fTop} width={bar} height={y(0) - fTop} rx={2} className="s1" />}
              {d.failed > 0 && <rect x={x} y={xTop} width={bar} height={Math.max(1, fTop - xTop - 2)} rx={2} className="s2" />}
              {(daily.length - 1 - i) % 7 === 0 && ( /* today, then every 7 days back: labels never collide */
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
            <thead><tr><th>Day</th><th className="num">Finished</th><th className="num">Failed</th></tr></thead>
            <tbody>
              {daily.filter((d) => d.finished + d.failed > 0).map((d) => (
                <tr key={d.day}><th scope="row">{dayLabel(d.day)}</th><td className="num">{d.finished}</td><td className="num">{d.failed}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}

/** One series of horizontal bars with the value written at the end (no legend needed: the title names it). */
function Bars({ title, rows, series = 1, empty }: {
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

export function UsageCharts({ usage }: { usage: Usage }) {
  const t = usage.totals;
  const fb = usage.feedback;
  const rated = fb.up + fb.down;
  return (
    <>
      <section aria-labelledby="overview">
        <h2 id="overview">Overview</h2>
        <dl className="stats">
          <Stat label="Analyses, all time" value={String(t.analyses)} note={`${t.last_7_days} in the last 7 days`} />
          <Stat label="Finished" value={pct(t.success_rate)} note={`${t.finished} finished, ${t.failed} failed`} />
          <Stat label="Average time" value={t.avg_minutes === null ? "-" : `${t.avg_minutes} min`} />
          <Stat label="Average quality" value={t.avg_quality === null ? "-" : `${t.avg_quality} / 100`} />
          <Stat label="People" value={String(t.people)} note="who ran an analysis" />
          <Stat label="Found it useful" value={rated ? pct(fb.up / rated) : "-"} note={`${rated} ratings`} />
        </dl>
        <DailyChart daily={usage.daily} />
        <div className="chart-grid">
          <Bars title="Most researched companies" empty="No analyses yet."
            rows={usage.companies.map((c) => ({ label: c.name, value: c.runs }))} />
          <Bars title="Research depth" empty="No analyses yet."
            rows={usage.depths.map((d) => ({ label: DEPTH_NAME[d.depth] ?? d.depth, value: d.runs }))} />
          <Bars title="Why analyses failed" series={2} empty="No failed analyses."
            rows={usage.failures.map((f) => ({ label: f.reason, value: f.runs }))} />
        </div>
      </section>

      <section aria-labelledby="feedback">
        <h2 id="feedback">Feedback</h2>
        <p className="meta">{fb.up} useful, {fb.down} not useful.</p>
        <figure className="chart">
          <figcaption>
            <span className="chart-title">Reasons people gave</span>
            <span className="legend">
              <span><i className="sw sw-1" aria-hidden="true" />Useful</span>
              <span><i className="sw sw-2" aria-hidden="true" />Not useful</span>
            </span>
          </figcaption>
          {fb.reasons.length === 0 ? <p className="small muted">No reasons ticked yet.</p> : (
            <ul className="hbars">
              {fb.reasons.map((r) => {
                const max = Math.max(...fb.reasons.map((x) => x.count));
                return (
                  <li key={r.label} title={`${r.label}: ${r.count}`}>
                    <span className="hbar-label">{r.label}</span>
                    <span className="hbar-track"><span className={`hbar ${r.positive ? "s1" : "s2"}`} style={{ width: `${(r.count / max) * 100}%` }} /></span>
                    <span className="hbar-value">{r.count}</span>
                  </li>
                );
              })}
            </ul>
          )}
        </figure>
        {fb.recent.length > 0 && (
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th>Rating</th><th>Company</th><th>Account</th><th>Reasons and comment</th><th>When</th></tr></thead>
              <tbody>
                {fb.recent.map((f) => (
                  <tr key={f.run_id}>
                    <td className="small">{f.rating > 0 ? "Useful" : "Not useful"}</td>
                    <th scope="row"><Link href={`/analysis?id=${encodeURIComponent(f.run_id)}`}>{f.target}</Link></th>
                    <td className="small">{f.email}</td>
                    <td className="small">{f.reasons.join(", ")}{f.comment && <><br /><span className="muted">&ldquo;{f.comment}&rdquo;</span></>}</td>
                    <td className="small">{when(f.ts)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
