"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError, post } from "@/lib/api";
import { duration, ordinal, when } from "@/lib/format";
import type { AnalysisDetail, Choice } from "@/lib/types";
import { Icon } from "../Icon";
import { MeetingBrief } from "@/components/MeetingBrief";
import { ShareLink } from "@/components/ShareLink";
import { DeleteAnalysis } from "../DeleteAnalysis";
import { FeedbackPanel } from "../FeedbackPanel";
import { Loading } from "../Loading";
import { Problem, RequireUser } from "../RequireUser";
import { Count, Feed, Meter, PhaseList, useServerNow } from "../RunProgress";

export function AnalysisView() {
  return <RequireUser>{() => <Analysis />}</RequireUser>;
}

function Analysis() {
  const router = useRouter();
  const [id, setId] = useState<string | null>(null);
  const [data, setData] = useState<AnalysisDetail | null>(null);
  const [error, setError] = useState("");
  const [gone, setGone] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  async function refresh() {
    if (!data) return;
    setRefreshing(true);
    setError("");
    try {
      const r = await post<{ run_id: string }>(`/api/analyses/${encodeURIComponent(data.run_id)}/refresh`);
      window.location.assign(`/analysis?id=${encodeURIComponent(r.run_id)}`); // a full load: the page reads its id once
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't start the refresh. Please try again.");
      setRefreshing(false);
    }
  }

  useEffect(() => {
    setId(new URLSearchParams(window.location.search).get("id") ?? "");
  }, []);

  useEffect(() => {
    if (!id) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const tick = async () => {
      try {
        const d = await api<AnalysisDetail>(`/api/analyses/${encodeURIComponent(id)}`);
        if (stopped) return;
        setData(d);
        setError("");
        if (d.status === "queued" || d.status === "running") timer = setTimeout(tick, 2500);
      } catch (e) {
        if (stopped) return;
        if (e instanceof ApiError && e.status === 404) setGone(true);
        else {
          setError(e instanceof Error ? e.message : "Couldn't load the analysis.");
          timer = setTimeout(tick, 6000);
        }
      }
    };
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [id]);

  useEffect(() => {
    if (data) document.title = `${data.target} | Resurge`;
  }, [data]);

  const live = data?.status === "queued" || data?.status === "running";
  const now = useServerNow(data?.now, live);

  if (id === "" || gone) {
    return (
      <div className="wrap page">
        <header className="page-head"><h1>Analysis not found</h1></header>
        <p>It doesn&apos;t exist or belongs to another account. <Link href="/dashboard">Back to your analyses</Link></p>
      </div>
    );
  }
  if (!data) return <div className="wrap page"><Problem message={error} />{!error && <Loading label="Loading the analysis" screen />}</div>;

  const phases = data.progress?.phases ?? [];
  const counts = data.progress?.counts;
  const took = data.started_at && data.finished_at ? data.finished_at - data.started_at : null;
  const deck = data.files.find((f) => f.href.endsWith(".pptx"));

  if (live) {
    const waiting = data.status === "queued";
    const since = waiting ? data.created_at : (data.started_at ?? data.created_at);
    const elapsed = now - since;
    const slow = !waiting && elapsed > (data.slow_after_s ?? 1500);
    const active = phases.findIndex((p) => p.state === "active");
    return (
      <div className="wrap page run reveal">
        <header className="page-head">
          <Link className="return-link" href="/dashboard"><Icon name="back" />Workspace</Link>
          <h1>{data.target}</h1>
          <p className="live" aria-live="polite">
            <span className="live-dot" aria-hidden="true" />
            {waiting
              ? (data.position > 1 ? `${ordinal(data.position)} in line` : "Next in line")
                + (data.wait_minutes && data.wait_minutes > 1 ? `, starts in about ${data.wait_minutes} min` : "")
              : active >= 0 ? `Step ${active + 1} of ${phases.length}: ${phases[active].title}` : data.status_text}
          </p>
        </header>
        <Problem message={error} />

        <Meter elapsed={elapsed} waiting={waiting} slow={slow} phases={phases} now={now} counts={counts}
          runKey={data.run_id}
          label={waiting ? "waiting: it starts when the analysis ahead finishes"
            : `elapsed (${data.typical ?? "usually 15 to 25 minutes"})`} />

        {!!data.progress?.companies?.length && (
          <section className="ledger" aria-labelledby="coverage">
            <h2 id="coverage">Source coverage</h2>
            <table>
              <thead><tr><th>Company</th><th>Pages read</th><th>Verified facts</th></tr></thead>
              <tbody>{data.progress.companies.map(c => (
                <tr key={c.name}>
                  <th scope="row">{c.name}</th>
                  <td><Count value={c.pages} /></td>
                  <td>{c.facts === null ? <span className="muted">Pending</span> : <Count value={c.facts} />}</td>
                </tr>
              ))}</tbody>
            </table>
            <p className="note">Each company’s fact count appears when its research finishes, before the final review.</p>
          </section>
        )}
        <div className="run-grid">
          <section aria-labelledby="steps-title" className="run-steps">
            <h2 id="steps-title" className="sr-only">Steps</h2>
            {phases.length > 0 && <PhaseList phases={phases} now={now} live />}
            <p className="note">
              You can close this page. The research keeps running and the report appears on{" "}
              <Link href="/dashboard">your workspace</Link> when it is ready.
            </p>
            <p className="run-stop">
              <DeleteAnalysis live runId={data.run_id} target={data.target} onDeleted={() => router.push("/dashboard")} />
            </p>
          </section>
          <Feed events={data.events} />
        </div>
      </div>
    );
  }

  return (
    <div className="wrap page run reveal">
      <Link className="return-link" href="/dashboard"><Icon name="back" />Workspace</Link>
      <header className={data.status === "done" ? "page-head workspace-banner" : "page-head"}>
        <p className="eyebrow">Company research</p>
        <h1>{data.target}</h1>
        {data.status === "done" && data.finished_at && (
          <p className="meta">
            Finished {when(data.finished_at)}{took !== null && <span className="duration"> · {duration(took)}</span>}
          </p>
        )}
      </header>
      <Problem message={error} />

      {data.status === "done" && data.summary && (
        <section aria-label="Result" className="result-block">
          <div className="btn-row report-actions">
            {data.report_url && <a className="btn" href={data.report_url}><Icon name="report" />Open the report</a>}
            {data.pdf_url && <a className="btn secondary" href={data.pdf_url} download><Icon name="download" />Download PDF</a>}
            {deck && <a className="btn secondary" href={deck.href} download><Icon name="slides" />Download slides</a>}
            {data.ask_url && <a className="btn secondary" href={data.ask_url}><Icon name="chat" />Ask a question</a>}
          </div>
          <div className="summary-layout">
            <div>
              <h2>Executive summary</h2>
              {data.summary.headline && <p className="verdict">{data.summary.headline}</p>}
              {data.summary.summary.split(/\n\s*\n/).filter(Boolean).map((para, i) => (
                <p key={i} className="measure summary-p">{para}</p>
              ))}
            </div>
            <dl className="facts-row">
              <div><dt>Compared with</dt><dd>{data.summary.competitors.join(", ") || "None found, so the report covers the company alone. If you know some, start a new analysis and name them under Research options."}</dd></div>
              <div><dt>Verified facts</dt><dd><Count value={data.summary.facts} /></dd></div>
              <div><dt>Quality score</dt><dd>{data.summary.quality.toFixed(0)} / 100</dd></div>
            </dl>
          </div>
          {data.tailored.length > 0 && (
            <details className="more tailored">
              <summary>Tailored to your earlier feedback</summary>
              <ul className="small">{data.tailored.map((t) => <li key={t}>{t}</li>)}</ul>
            </details>
          )}
        </section>
      )}

      {data.status === "done" && data.changes && (
        <section aria-labelledby="changes-title" className="changes">
          <h2 id="changes-title" className="feedback-title">
            What changed{data.changes.since ? ` since your report of ${when(data.changes.since)}` : " since your last report"}
          </h2>
          {data.changes.items.length > 0
            ? <ul>{data.changes.items.map((c) => <li key={c}>{c}</li>)}</ul>
            : <p className="small muted">Nothing new was found: the facts match your last report.</p>}
        </section>
      )}

      {data.status === "done" && data.summary && data.brief_kinds && data.brief_kinds.length > 0 && (
        <MeetingBrief runId={data.run_id} kinds={data.brief_kinds} />
      )}

      {data.can_rate && data.summary && (
        <FeedbackPanel runId={data.run_id} saved={data.feedback} options={data.feedback_options} />
      )}

      {data.status === "done" && data.missing && (
        <section>
          <Problem message="The report files for this analysis are no longer on this server." />
          <p><Link href="/dashboard">Start a new analysis</Link></p>
        </section>
      )}

      {data.status === "unclear" && <PickCompany runId={data.run_id} question={data.error} choices={data.choices} />}

      {data.status === "failed" && (
        <section>
          <Problem message={data.error || "The research could not finish."} />
          <div className="btn-row">
            <Link className="btn" href={`/dashboard?company=${encodeURIComponent(data.target)}`}>Try again</Link>
            <Link className="btn secondary" href="/dashboard">Back to your analyses</Link>
          </div>
        </section>
      )}

      {phases.some((p) => p.started) && (
        <details className="more how-ran" open={data.status === "failed"}>
          <summary>How this analysis ran</summary>
          <PhaseList phases={phases} now={now} live={false} />
          {counts && (
            <p className="note">
              {counts.pages} pages read, {counts.facts} facts verified, {counts.ai_calls} AI calls
            </p>
          )}
        </details>
      )}

      {data.status === "done" && data.summary && data.share_url !== undefined && (
        <section aria-label="Share and refresh" className="tools">
          <ShareLink runId={data.run_id} initial={data.share_url} />
          <div className="tool">
            <h3>Refresh the research</h3>
            <p className="small muted">Research gets old. A refresh studies the company again and shows what changed
              since this report. It uses one of today&apos;s analyses.</p>
            <button type="button" className="btn secondary small" disabled={refreshing} onClick={refresh}>
              {refreshing ? "Starting" : "Refresh now"}
            </button>
          </div>
        </section>
      )}

      <p className="run-delete">
        <DeleteAnalysis runId={data.run_id} target={data.target} onDeleted={() => router.push("/dashboard")} />
      </p>
    </div>
  );
}

/** Several businesses go by the name typed: the person picks one (or types its website) and the research starts
 * again from that website, with the same competitors and questions. */
function PickCompany({ runId, question, choices }: { runId: string; question: string | null; choices: Choice[] }) {
  const [website, setWebsite] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function choose(site: string) {
    setBusy(true);
    setError("");
    try {
      const r = await post<{ run_id: string }>(`/api/analyses/${encodeURIComponent(runId)}/choose`, { website: site });
      window.location.assign(`/analysis?id=${encodeURIComponent(r.run_id)}`); // a full load: the page reads its id once
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't start the research. Please try again.");
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="pick">
      <h2 id="pick">{question || "Which one did you mean?"}</h2>
      <p className="muted">
        {choices.length ? "Pick one and the research starts from its website." : "Enter its website and the research starts from there."}{" "}
        This didn&apos;t use one of today&apos;s analyses.
      </p>
      <Problem message={error} />
      <ul className="pick-list">
        {choices.map((c) => (
          <li key={c.website}>
            <button className="pick" type="button" disabled={busy} onClick={() => void choose(c.website)}>
              <strong>{c.name}</strong> <span className="muted">{c.website.replace(/^https?:\/\//, "")}</span>
              {c.description && <span className="pick-what">{c.description}</span>}
            </button>
          </li>
        ))}
      </ul>
      <form className="field" onSubmit={(e) => { e.preventDefault(); if (website.trim()) void choose(website.trim()); }}>
        <label htmlFor="pick-site">{choices.length ? "Not listed? Enter its website" : "Its website"}</label>
        <div className="big-input">
          <input id="pick-site" type="text" maxLength={300} placeholder="For example: acme.com" autoComplete="off"
            value={website} onChange={(e) => setWebsite(e.target.value)} />
          <button className="btn" type="submit" disabled={busy || !website.trim()}>{busy ? "Starting..." : "Research it"}</button>
        </div>
      </form>
    </section>
  );
}
