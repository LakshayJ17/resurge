"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, post } from "@/lib/api";
import { takeDraft } from "@/lib/draft";
import { when } from "@/lib/format";
import type { AnalysisDetail, Job, SiteConfig, User } from "@/lib/types";
import { Icon } from "../Icon";
import { Arrow } from "../Logo";
import { DeleteAnalysis } from "../DeleteAnalysis";
import { Loading } from "../Loading";
import { Problem, RequireUser } from "../RequireUser";

export function DashboardView() {
  return <RequireUser>{(user, session) => <Dashboard user={user} config={session.config} />}</RequireUser>;
}

function Dashboard({ user, config }: { user: User; config: SiteConfig }) {
  const router = useRouter();
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [query, setQuery] = useState("");
  const [remaining, setRemaining] = useState<number | null>(user.remaining);
  const [advanced, setAdvanced] = useState(false);
  const [company, setCompany] = useState("");
  const [competitors, setCompetitors] = useState("");
  const [industry, setIndustry] = useState("");
  const [audience, setAudience] = useState("");
  const [maxCompetitors, setMaxCompetitors] = useState(config.discovery_limit);
  const [region, setRegion] = useState("");
  const [focus, setFocus] = useState("");
  const [questions, setQuestions] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [leaving, setLeaving] = useState<string | null>(null); // a deleted row fading out

  const load = useCallback(async () => {
    try {
      const d = await api<{ jobs: Job[]; remaining: number | null }>("/api/analyses");
      setJobs(d.jobs);
      setRemaining(d.remaining);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't load your analyses.");
    }
  }, []);

  useEffect(() => {
    void load();
    const params = new URLSearchParams(window.location.search);
    const again = params.get("company");
    if (params.get("draft") === "1") {
      const draft = takeDraft();
      if (draft) {
        setCompany(draft.company);
        setCompetitors(draft.competitors);
        setQuestions(draft.questions);
        setAdvanced(Boolean(draft.competitors || draft.questions));
        window.history.replaceState(null, "", "/dashboard");
      }
    }
    if (again) setCompany(again.slice(0, 300));
  }, [load]);

  const active = jobs?.some((j) => j.status === "queued" || j.status === "running");
  useEffect(() => {
    if (!active) return;
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [active, load]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const r = await post<{ run_id: string }>("/api/analyses", {
        company, competitors, questions, region, focus, industry, audience, max_competitors: competitors.trim() ? undefined : maxCompetitors,
      });
      router.push(`/analysis?id=${encodeURIComponent(r.run_id)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
      setBusy(false);
    }
  }

  const needle = query.trim().toLowerCase();
  const [filter, setFilter] = useState("All");
  const shown = jobs?.filter(j => filter === "All" || (filter === "Ready" ? j.status === "done" :
    filter === "In progress" ? ["running", "queued"].includes(j.status) : ["failed","unclear"].includes(j.status))).filter((job) => job.target.toLowerCase().includes(needle)) ?? [];
  const out = remaining === 0;
  return (
    <div className="wrap page reveal workspace">
      {active && <aside className="in-flight" aria-label="Ongoing research">
        {jobs?.filter(j => ["running","queued"].includes(j.status)).map(j =>
          <Link key={j.run_id} href={`/analysis?id=${encodeURIComponent(j.run_id)}`}>
            <strong>{j.target}</strong><span>{j.status_text}</span><b>View progress →</b>
          </Link>)}
      </aside>}
      <div className="composer">
        <header className="page-head">
          <h1>New analysis</h1>
          <p className="meta">
            {remaining === null ? "No daily limit"
              : `${remaining} of ${config.runs_per_user_day} analyses left today.`}
          </p>
        </header>

        <form onSubmit={submit}>
          <Problem message={error || (user.paused ? "Your account is paused for 24 hours because several requests were blocked by the safety checks." : "")} />
          <div className="field">
            <label htmlFor="company">Company, product or market</label>
            <div className="big-input">
              <div className="subject-search">
                <input id="company" type="text" required maxLength={300} placeholder="Enter a name or website"
                  autoComplete="off" value={company} onChange={(e) => setCompany(e.target.value)} />
              </div>
              <button className="btn" type="submit" disabled={busy || out}>{busy ? "Starting…" : <>Start research <Arrow /></>}</button>
            </div>
            {out && <p className="hint" style={{ marginTop: 8 }}>You have used today&apos;s analyses. More tomorrow.</p>}
          </div>
          <details className="more" open={advanced} onToggle={e => setAdvanced(e.currentTarget.open)}>
            <summary>Research options</summary>
            <div className="research-fields">
              <div className="field">
                <label htmlFor="questions">Questions you want answered</label>
                <p className="hint">Optional. One per line, up to three.</p>
                <textarea id="questions" maxLength={900} value={questions} onChange={(e) => setQuestions(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="focus">Focus areas</label>
                <input id="focus" maxLength={400} placeholder="Pricing, integrations" value={focus} onChange={(e) => setFocus(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="industry">Industry</label>
                <input id="industry" maxLength={100} value={industry} onChange={(e) => setIndustry(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="audience">Report audience</label>
                <input id="audience" placeholder="Executive team" maxLength={100} value={audience} onChange={(e) => setAudience(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="region">Market region</label>
                <input id="region" maxLength={80} placeholder="Global" value={region} onChange={(e) => setRegion(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="competitors">Competitors to include</label>
                <p className="hint">Enter up to {config.named_limit} names or websites, separated by commas. Leave blank for automatic discovery.</p>
                <input id="competitors" type="text" maxLength={1000} autoComplete="off" value={competitors}
                  onChange={(e) => setCompetitors(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="max-competitors">Automatic discovery</label>
                <select id="max-competitors" disabled={!!competitors.trim()} value={competitors.trim() ? "" : maxCompetitors}
                  onChange={e => setMaxCompetitors(Number(e.target.value))}>
                  {competitors.trim() && <option value="">Using your list</option>}
                  {Array.from({length: config.discovery_limit}, (_, i) =>
                    <option key={i} value={i+1}>Up to {i+1} competitor{i ? "s" : ""}</option>)}
                </select>
              </div>
            </div>
          </details>
        </form>
      </div>

      <section aria-labelledby="yours">
        <div className="library-head">
          <h2 id="yours">Research library</h2>
          {!!jobs?.length && <label className="history-search">
            <Icon name="search" />
            <input aria-label="Search research history" type="search" placeholder="Search reports" value={query}
              onChange={e => setQuery(e.target.value)} />
          </label>}
        </div>
        {!!jobs?.length && <div className="library-filters">
          {["All", "In progress", "Ready", "Needs attention"].map(f =>
            <button type="button" key={f} aria-pressed={filter===f} onClick={()=>setFilter(f)}>{f}</button>)}
        </div>}
        {jobs === null ? <Loading label="Loading your analyses" /> : jobs.length === 0 ? (
          <div className="empty reveal">
            <h3>Your first report will appear here</h3>
            <p>Start with a name or website above. You can close this tab while the research runs.</p>
            {config.sample && <a href="/sample">Read a sample report</a>}
          </div>
        ) : !shown.length ? (
          <div className="empty">No matching reports. <button className="link-btn" onClick={() => {setQuery(""); setFilter("All");}}>Clear filters</button></div>
        ) : (
          <div className="table-wrap reveal">
            <table className="t">
              <thead><tr><th>Subject</th><th>Started</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {shown.map((j) => (
                  <tr key={j.run_id} className={leaving === j.run_id ? "row-leaving" : undefined}>
                    <th scope="row">
                      <Link className="report-name" href={`/analysis?id=${encodeURIComponent(j.run_id)}`}>
                        {j.target}
                      </Link>
                      {j.status === "done" && <Finding job={j} />}
                    </th>
                    <td className="small">{when(j.created_at)}</td>
                    <td className="small">
                      {j.status === "running" || j.status === "queued" ? (
                        <span className="status"><span className="pulse" aria-hidden="true" />{j.status_text}</span>
                      ) : <span className={`state-${j.status}`}>{j.status_text}</span>}
                      {j.status === "running" && j.step && j.steps ? (
                        <span className="mini-bar" aria-hidden="true">
                          <span style={{ width: `${Math.round(((j.step - 0.5) / j.steps) * 100)}%` }} />
                        </span>
                      ) : null}
                    </td>
                    <td className="small row-actions">
                      <Link href={`/analysis?id=${encodeURIComponent(j.run_id)}`}>
                        {j.status === "done" ? "View report" : j.status === "failed" ? "Details" : j.status === "unclear" ? "Choose" : "View progress"}
                      </Link>
                      <DeleteAnalysis live={j.status === "running" || j.status === "queued"} runId={j.run_id} target={j.target}
                        onDeleted={() => {
                        setLeaving(j.run_id); // fade the row out, then drop it and refresh the counts
                        window.setTimeout(() => { setJobs((js) => js && js.filter((x) => x.run_id !== j.run_id)); void load(); }, 260);
                      }} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

function Finding({ job }: { job: Job }) {
  const [report, setReport] = useState<AnalysisDetail>();
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  return <details className="finding" onToggle={async e => {
    if (!e.currentTarget.open || report || busy) return;
    setBusy(true);
    setFailed(false);
    try { setReport(await api<AnalysisDetail>(`/api/analyses/${encodeURIComponent(job.run_id)}`)); }
    catch { setFailed(true); }
    finally { setBusy(false); }
  }}>
    <summary>Key finding</summary>
    {report?.summary ? <>
      <p>{report.summary.headline || report.summary.summary}</p>
      <small>{report.summary.facts} verified facts · {report.summary.competitors.length} competitor{report.summary.competitors.length === 1 ? "" : "s"}</small>
      {report.changes?.items.length ? <p>Since the last report — {report.changes.items[0]}</p> : null}
    </> : failed || report ? "Preview unavailable. Open the report for details." : "Loading finding…"}
  </details>;
}
