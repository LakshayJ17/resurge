"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, post } from "@/lib/api";
import { clock, DEPTH_NAME, duration, stopwatch, when } from "@/lib/format";
import type { AdminData, JobStatus } from "@/lib/types";
import { Bars, DailyChart, Delta, pct, QualityChart, Quota, Stat } from "../AdminCharts";
import { Loading } from "../Loading";
import { Problem, RequireUser } from "../RequireUser";

const TABS = [
  { id: "overview", label: "Overview" }, { id: "analyses", label: "Analyses" }, { id: "people", label: "People" },
  { id: "feedback", label: "Feedback" }, { id: "models", label: "AI models" }, { id: "security", label: "Security" },
] as const;
type Tab = (typeof TABS)[number]["id"];
const RANGES = [7, 30, 90];
const REFRESH_MS = 30_000;

export function AdminView() {
  return (
    <RequireUser>
      {(user) => user.is_admin ? <Admin /> : (
        <div className="wrap page"><header className="page-head"><h1>Not found</h1></header>
          <p><Link href="/dashboard">Back to your analyses</Link></p></div>
      )}
    </RequireUser>
  );
}

function Admin() {
  const router = useRouter();
  const [data, setData] = useState<AdminData | null>(null);
  const [error, setError] = useState("");
  const [reauth, setReauth] = useState("");
  const [days, setDays] = useState(30);
  const [tab, setTab] = useState<Tab>("overview");
  const [loadedAt, setLoadedAt] = useState(0);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (range: number) => {
    setBusy(true);
    try {
      setData(await api<AdminData>(`/api/admin?days=${range}`));
      setLoadedAt(Date.now() / 1000);
      setError("");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setReauth(e.message);
      else if (e instanceof ApiError && e.status === 404) router.replace("/dashboard"); // no longer an admin
      else setError(e instanceof ApiError ? e.message : "Couldn't load the dashboard.");
    } finally {
      setBusy(false);
    }
  }, [router]);

  useEffect(() => { void load(days); }, [load, days]);
  // keep "right now" current while the page is open and visible
  useEffect(() => {
    const t = setInterval(() => { if (document.visibilityState === "visible") void load(days); }, REFRESH_MS);
    return () => clearInterval(t);
  }, [load, days]);
  // the tab lives in the address (#models), so a refresh or a shared link opens the same one
  useEffect(() => {
    const fromHash = () => {
      const h = window.location.hash.slice(1);
      if (TABS.some((t) => t.id === h)) setTab(h as Tab);
    };
    fromHash();
    window.addEventListener("hashchange", fromHash);
    return () => window.removeEventListener("hashchange", fromHash);
  }, []);

  function choose(t: Tab) {
    setTab(t);
    history.replaceState(null, "", `#${t}`);
  }

  async function logInAgain() {
    try { await post("/api/logout"); } catch { /* already gone */ }
    window.location.assign("/login?next=" + encodeURIComponent("/admin"));
  }

  async function toggle(id: number, email: string, disabled: boolean) {
    if (!disabled && !window.confirm(`Disable ${email}? They are logged out everywhere and can't log in until you enable the account again.`)) return;
    try {
      await post(`/api/admin/users/${id}/${disabled ? "enable" : "disable"}`);
      await load(days);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
    }
  }

  if (reauth) {
    return (
      <div className="wrap page">
        <header className="page-head"><p className="eyebrow">Admin</p><h1>Log in again</h1></header>
        <p className="lede">{reauth}</p>
        <div className="btn-row"><button type="button" className="btn" onClick={logInAgain}>Log in again</button></div>
      </div>
    );
  }
  if (!data) return <div className="wrap page"><Problem message={error} />{!error && <Loading label="Loading the dashboard" screen />}</div>;

  return (
    <div className="wrap wide page reveal admin">
      <header className="page-head admin-head">
        <div>
          <p className="eyebrow">Admin</p>
          <h1>Dashboard</h1>
          <p className="meta">{data.now.users} accounts. Updated {clock(loadedAt)}, refreshes every 30 seconds.</p>
        </div>
        <div className="admin-tools">
          <div className="seg" role="group" aria-label="Period">
            {RANGES.map((r) => (
              <button key={r} type="button" aria-pressed={days === r} onClick={() => setDays(r)}>{r} days</button>
            ))}
          </div>
          <button type="button" className="btn secondary small" onClick={() => load(days)} disabled={busy}>
            {busy ? "Refreshing" : "Refresh"}
          </button>
        </div>
      </header>
      <Problem message={error} />
      <RightNow now={data.now} />

      <div className="tabs" role="tablist" aria-label="Dashboard sections"
        onKeyDown={(e) => {
          const i = TABS.findIndex((t) => t.id === tab);
          const next = e.key === "ArrowRight" ? i + 1 : e.key === "ArrowLeft" ? i - 1 : null;
          if (next === null) return;
          e.preventDefault();
          const t = TABS[(next + TABS.length) % TABS.length].id;
          choose(t);
          document.getElementById(`tab-${t}`)?.focus();
        }}>
        {TABS.map((t) => (
          <button key={t.id} id={`tab-${t.id}`} type="button" role="tab" aria-selected={tab === t.id}
            aria-controls={`panel-${t.id}`} tabIndex={tab === t.id ? 0 : -1} onClick={() => choose(t.id)}>
            {t.label}{t.id === "security" && data.security.week.some((w) => w.problem) && <span className="dot" aria-label="(refusals this week)" />}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`} className="tab-panel">
        {tab === "overview" && <Overview data={data} />}
        {tab === "analyses" && <Analyses jobs={data.jobs} />}
        {tab === "people" && <People users={data.users} onToggle={toggle} />}
        {tab === "feedback" && <FeedbackTab usage={data.usage} />}
        {tab === "models" && <Models models={data.models} />}
        {tab === "security" && <Security security={data.security} />}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ right now */
function RightNow({ now }: { now: AdminData["now"] }) {
  const run = now.running[0];
  const [, setTick] = useState(0); // re-render every second so the clock moves
  const base = useRef({ server: now.server_time, client: Date.now() / 1000 });
  useEffect(() => { base.current = { server: now.server_time, client: Date.now() / 1000 }; }, [now.server_time]);
  useEffect(() => {
    if (!run) return;
    const t = setInterval(() => setTick((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, [run]);
  const serverNow = base.current.server + (Date.now() / 1000 - base.current.client);
  const elapsed = run?.started_at ? serverNow - run.started_at : 0;
  const backup = now.backup_age_h;
  return (
    <dl className="now" aria-label="Right now">
      <div className="now-run">
        <dt>Running now</dt>
        {run ? (
          <dd>
            <Link href={`/analysis?id=${encodeURIComponent(run.run_id)}`}><b>{run.target}</b></Link>
            <span className="small muted"> · {DEPTH_NAME[run.depth]} · {run.email}</span>
            <span className="small block">{run.status_text}</span>
            <span className="now-bar" aria-hidden="true"><span style={{ width: `${Math.min(100, (elapsed / run.typical_s) * 100)}%` }} /></span>
            <span className="small muted">{stopwatch(elapsed)} so far · usually about {duration(run.typical_s)}
              {elapsed > run.typical_s * 1.5 && <b className="warn-text"> · slower than usual</b>}</span>
            {now.running.length > 1 && <span className="small muted block">and {now.running.length - 1} more</span>}
          </dd>
        ) : <dd className="muted">Nothing running</dd>}
      </div>
      <div>
        <dt>Waiting in line</dt>
        <dd><b className="big">{now.queued.length}</b>
          {now.queued[0] && <span className="small muted block">next: {now.queued[0].target} ({now.queued[0].email})</span>}
        </dd>
      </div>
      <div>
        <dt>Analyses today</dt>
        <dd><b className="big">{now.today}</b><span className="small muted"> of {now.cap}</span>
          <span className="now-bar" aria-hidden="true"><span style={{ width: `${Math.min(100, (now.today / Math.max(1, now.cap)) * 100)}%` }} /></span>
          <span className="small muted block">{now.today >= now.cap ? "Daily limit reached for everyone" : "resets at midnight UTC"}</span>
        </dd>
      </div>
      <div>
        <dt>Last backup</dt>
        <dd>
          {backup === null ? <span className="muted">Not set up on this server</span>
            : backup > 30 ? <span className="warn-text"><b aria-hidden="true">!</b> {Math.round(backup)} hours ago: late</span>
              : <span><b className="big">{backup < 1 ? "<1" : Math.round(backup)}</b><span className="small muted"> hours ago</span></span>}
        </dd>
      </div>
    </dl>
  );
}

/* ------------------------------------------------------------------ overview */
function Overview({ data }: { data: AdminData }) {
  const u = data.usage, t = u.totals, p = u.previous;
  const rated = u.feedback.up + u.feedback.down;
  return (
    <>
      <p className="meta">Last {u.days} days, compared with the {u.days} days before.</p>
      <dl className="stats">
        <Stat label="Analyses" value={String(t.analyses)}><Delta now={t.analyses} before={p.analyses} /></Stat>
        <Stat label="Finished" value={pct(t.success_rate)} note={`${t.finished} finished, ${t.failed} failed`}>
          <Delta now={t.success_rate} before={p.success_rate} unit=" points" scale={100} />
        </Stat>
        <Stat label="Average time" value={t.avg_minutes === null ? "-" : `${t.avg_minutes} min`}>
          <Delta now={t.avg_minutes} before={p.avg_minutes} unit=" min" better="down" digits={1} />
        </Stat>
        <Stat label="Average quality" value={t.avg_quality === null ? "-" : `${t.avg_quality} / 100`}>
          <Delta now={t.avg_quality} before={p.avg_quality} digits={1} />
        </Stat>
        <Stat label="People" value={String(t.people)} note="who ran an analysis"><Delta now={t.people} before={p.people} /></Stat>
        <Stat label="Found it useful" value={rated ? pct(u.feedback.up / rated) : "-"} note={`${rated} ratings`} />
      </dl>
      <DailyChart daily={u.daily} />
      <QualityChart daily={u.daily} />
      <div className="chart-grid">
        <Bars title="Most researched companies" empty="No analyses in this period."
          rows={u.companies.map((c) => ({ label: c.name, value: c.runs }))} />
        <Bars title="Research depth" empty="No analyses in this period."
          rows={u.depths.map((d) => ({ label: DEPTH_NAME[d.depth] ?? d.depth, value: d.runs }))} />
        <Bars title="Why analyses failed" series={2} empty="No failed analyses in this period."
          rows={u.failures.map((f) => ({ label: f.reason, value: f.runs }))} />
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ analyses */
const STATUS_FILTER: { value: "" | JobStatus; label: string }[] = [
  { value: "", label: "All" }, { value: "running", label: "Running" }, { value: "queued", label: "Waiting" },
  { value: "done", label: "Finished" }, { value: "failed", label: "Failed" },
];

function Search({ value, onChange, label }: { value: string; onChange: (v: string) => void; label: string }) {
  return (
    <label className="search">
      <span className="sr-only">{label}</span>
      <input type="search" placeholder={label} value={value} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}

function Analyses({ jobs }: { jobs: AdminData["jobs"] }) {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<"" | JobStatus>("");
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return jobs.filter((j) => (!status || j.status === status)
      && (!needle || j.target.toLowerCase().includes(needle) || j.email.toLowerCase().includes(needle)));
  }, [jobs, q, status]);
  return (
    <>
      <div className="filters">
        <Search value={q} onChange={setQ} label="Search company or account" />
        <div className="seg" role="group" aria-label="Status">
          {STATUS_FILTER.map((s) => (
            <button key={s.label} type="button" aria-pressed={status === s.value} onClick={() => setStatus(s.value)}>{s.label}</button>
          ))}
        </div>
        <span className="small muted" aria-live="polite">{shown.length} of {jobs.length}</span>
      </div>
      <div className="table-wrap">
        <table className="t">
          <thead><tr><th>Company</th><th>Account</th><th>Depth</th><th>Started</th><th className="num">Took</th>
            <th className="num">Quality</th><th>Status</th><th><span className="sr-only">Link</span></th></tr></thead>
          <tbody>
            {shown.map((j) => (
              <tr key={j.run_id}>
                <th scope="row">{j.target}</th>
                <td className="small">{j.email}</td>
                <td className="small">{DEPTH_NAME[j.depth] ?? j.depth}</td>
                <td className="small">{when(j.created_at)}</td>
                <td className="small num">{j.started_at && j.finished_at ? duration(j.finished_at - j.started_at) : "-"}</td>
                <td className="small num">{j.quality ?? "-"}</td>
                <td className="small"><span className={`status s-${j.status}`}>{j.status_text}</span>
                  {j.error && <span className="muted block">{j.error}</span>}</td>
                <td className="small"><Link href={`/analysis?id=${encodeURIComponent(j.run_id)}`}>Open</Link></td>
              </tr>
            ))}
          </tbody>
        </table>
        {shown.length === 0 && <p className="small muted">No analyses match.</p>}
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ people */
function People({ users, onToggle }: { users: AdminData["users"]; onToggle: (id: number, email: string, disabled: boolean) => void }) {
  const [q, setQ] = useState("");
  const shown = users.filter((u) => u.email.toLowerCase().includes(q.trim().toLowerCase()));
  return (
    <>
      <div className="filters">
        <Search value={q} onChange={setQ} label="Search accounts" />
        <span className="small muted" aria-live="polite">{shown.length} of {users.length}</span>
      </div>
      <div className="table-wrap">
        <table className="t">
          <thead><tr><th>Account</th><th>Joined</th><th>Last log-in</th><th className="num">Analyses</th>
            <th className="num">Failed log-ins</th><th>State</th><th><span className="sr-only">Action</span></th></tr></thead>
          <tbody>
            {shown.map((u) => (
              <tr key={u.id}>
                <th scope="row">{u.email}{u.is_admin && <span className="tag"> admin</span>}{u.you && <span className="tag"> you</span>}</th>
                <td className="small">{when(u.created_at)}</td>
                <td className="small">{u.last_login ? when(u.last_login) : "-"}</td>
                <td className="small num">{u.runs}{u.failed > 0 && <span className="muted"> ({u.failed} failed)</span>}</td>
                <td className="small num">{u.failed_logins}</td>
                <td className="small">{u.disabled ? <span className="status s-failed">Disabled</span>
                  : u.locked ? <span className="status s-queued">Locked for now</span> : "Active"}</td>
                <td className="small">
                  {!u.you && (
                    <button className="link-btn" type="button" onClick={() => onToggle(u.id, u.email, u.disabled)}>
                      {u.disabled ? "Enable" : "Disable"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ feedback */
function FeedbackTab({ usage }: { usage: AdminData["usage"] }) {
  const fb = usage.feedback;
  const max = Math.max(1, ...fb.reasons.map((x) => x.count));
  return (
    <>
      <p className="meta">Last {usage.days} days: {fb.up} useful, {fb.down} not useful.</p>
      <figure className="chart">
        <figcaption>
          <span className="chart-title">Reasons people gave</span>
          <span className="legend">
            <span><i className="sw sw-1" aria-hidden="true" />Useful</span>
            <span><i className="sw sw-2" aria-hidden="true" />Not useful</span>
          </span>
        </figcaption>
        {fb.reasons.length === 0 ? <p className="small muted">No reasons ticked in this period.</p> : (
          <ul className="hbars">
            {fb.reasons.map((r) => (
              <li key={r.label} title={`${r.label}: ${r.count}`}>
                <span className="hbar-label">{r.label}</span>
                <span className="hbar-track"><span className={`hbar ${r.positive ? "s1" : "s2"}`} style={{ width: `${(r.count / max) * 100}%` }} /></span>
                <span className="hbar-value">{r.count}</span>
              </li>
            ))}
          </ul>
        )}
      </figure>
      <h3 className="sub-title">Latest ratings</h3>
      {fb.recent.length === 0 ? <p className="small muted">No ratings yet.</p> : (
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
    </>
  );
}

/* ------------------------------------------------------------------ AI models */
function Models({ models }: { models: AdminData["models"] }) {
  return (
    <>
      <p className="meta">Free-tier use today (each provider&rsquo;s own day) and calls over the last 24 hours. When a model fails, runs move on to the next one.</p>
      <h3 className="sub-title">Providers</h3>
      {models.providers.length === 0 ? <p className="small muted">No provider is set up on this server.</p> : (
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th>Provider</th><th>Requests today</th><th className="num">Calls, 24 h</th><th className="num">Failed, 24 h</th><th>Note</th></tr></thead>
            <tbody>
              {models.providers.map((p) => (
                <tr key={p.name}>
                  <th scope="row">{p.name}</th>
                  <td><Quota used={p.requests_today} limit={p.daily_limit} label={`${p.name} requests today`} /></td>
                  <td className="small num">{p.calls}</td>
                  <td className="small num">{p.failed}{p.calls > 0 && p.failed > 0 && <span className="muted"> ({pct(p.failed / p.calls)})</span>}</td>
                  <td className="small muted">{!p.active ? "No key on this server" : p.trains_on_data ? "May train on prompts (off in private mode)" : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h3 className="sub-title">Models used in the last 24 hours</h3>
      {models.models.length === 0 ? <p className="small muted">No AI calls in the last 24 hours.</p> : (
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th>Model</th><th className="num">Calls</th><th className="num">Failed</th><th className="num">Typical time</th>
              <th>Daily quota</th><th>Latest error</th></tr></thead>
            <tbody>
              {models.models.map((m) => (
                <tr key={m.model}>
                  <th scope="row" className="mono">{m.model}</th>
                  <td className="small num">{m.calls}</td>
                  <td className="small num">{m.failed}</td>
                  <td className="small num">{m.seconds === null ? "-" : `${m.seconds} s`}</td>
                  <td>{m.requests_today === null ? <span className="small muted">-</span>
                    : <Quota used={m.requests_today} limit={m.daily_limit} label={`${m.model} requests today`} />}</td>
                  <td className="small muted">{m.last_error || ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h3 className="sub-title">Switched off for now</h3>
      {models.disabled.length === 0 ? <p className="small muted">None: every model is available.</p> : (
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th>Model</th><th>Back at</th><th>Why</th></tr></thead>
            <tbody>
              {models.disabled.map((d) => (
                <tr key={d.model}><th scope="row" className="mono">{d.model}</th><td className="small">{when(d.until)}</td>
                  <td className="small muted">{d.reason}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ security */
function Security({ security }: { security: AdminData["security"] }) {
  const [problems, setProblems] = useState(false);
  const events = problems ? security.events.filter((e) => e.problem) : security.events;
  const name = (e: string) => e.replaceAll("_", " ");
  return (
    <>
      <figure className="chart">
        <figcaption>
          <span className="chart-title">Last 7 days</span>
          <span className="legend">
            <span><i className="sw sw-1" aria-hidden="true" />Normal</span>
            <span><i className="sw sw-2" aria-hidden="true" />Refused or failed</span>
          </span>
        </figcaption>
        {security.week.length === 0 ? <p className="small muted">Nothing recorded this week.</p> : (
          <ul className="hbars">
            {security.week.map((w) => (
              <li key={w.event} title={`${name(w.event)}: ${w.count}`}>
                <span className="hbar-label">{name(w.event)}{w.problem && <span className="sr-only"> (refused or failed)</span>}</span>
                <span className="hbar-track"><span className={`hbar ${w.problem ? "s2" : "s1"}`}
                  style={{ width: `${(w.count / Math.max(...security.week.map((x) => x.count))) * 100}%` }} /></span>
                <span className="hbar-value">{w.count}</span>
              </li>
            ))}
          </ul>
        )}
      </figure>
      <div className="filters">
        <label className="check"><input type="checkbox" checked={problems} onChange={(e) => setProblems(e.target.checked)} /> Only refusals and failures</label>
        <span className="small muted" aria-live="polite">{events.length} events</span>
      </div>
      <div className="table-wrap">
        <table className="t">
          <thead><tr><th>Time</th><th>Event</th><th>Account</th><th>IP</th><th>Detail</th></tr></thead>
          <tbody>
            {events.map((e, i) => (
              <tr key={`${e.ts}-${i}`}>
                <td className="small">{when(e.ts)}</td>
                <td className="small">{e.problem ? <span className="status s-failed">{name(e.event)}</span> : name(e.event)}</td>
                <td className="small">{e.email}</td>
                <td className="small mono">{e.ip}</td>
                <td className="small muted">{e.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
