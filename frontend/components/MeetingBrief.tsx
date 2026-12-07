"use client";

import { useState } from "react";
import { ApiError, post } from "@/lib/api";
import type { Brief, BriefKind } from "@/lib/types";
import { Problem } from "./RequireUser";

/** One page for a meeting, written from the report's verified facts: pick the meeting, get talking points, numbers
 * to quote, the questions you'll be asked and what not to claim. Each line points to the fact and source under it.
 * A brief is saved with the report, so opening it again is instant. */
export function MeetingBrief({ runId, kinds }: { runId: string; kinds: BriefKind[] }) {
  const [kind, setKind] = useState(kinds.find((k) => k.ready)?.key ?? kinds[0]?.key ?? "");
  const [ready, setReady] = useState(() => new Set(kinds.filter((k) => k.ready).map((k) => k.key)));
  const [brief, setBrief] = useState<Brief | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const chosen = kinds.find((k) => k.key === kind);

  async function write(again = false) {
    setBusy(true);
    setError("");
    try {
      const b = await post<Brief>(`/api/analyses/${encodeURIComponent(runId)}/brief`, { kind, again });
      setBrief(b);
      setReady((r) => new Set(r).add(b.kind));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't write the brief. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!brief) return;
    try {
      await navigator.clipboard.writeText(asText(brief));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("Couldn't copy. Select the text and copy it instead.");
    }
  }

  const shown = brief && brief.kind === kind ? brief : null;
  return (
    <section aria-labelledby="mb-title" className="brief">
      <h2 id="mb-title" className="feedback-title">Prepare for a meeting</h2>
      <p className="small muted">One page from this report&apos;s verified facts: what to say, the numbers to quote and
        the questions you&apos;ll be asked.</p>
      <fieldset className="chips">
        <legend className="small">Which meeting?</legend>
        {kinds.map((k) => (
          <label key={k.key} className="chip">
            <input type="radio" name="meeting" checked={kind === k.key} onChange={() => setKind(k.key)} />
            <span>{k.label}</span>
          </label>
        ))}
      </fieldset>
      {chosen && <p className="small brief-hint">{chosen.hint}</p>}
      <Problem message={error} />
      {!shown && (
        <div className="btn-row">
          <button type="button" className="btn" disabled={busy || !kind} onClick={() => write()}>
            {busy ? "Writing the brief" : ready.has(kind) ? "Open the brief" : "Write the brief"}
          </button>
          {busy && <span className="small muted" role="status">This takes about half a minute.</span>}
        </div>
      )}
      {shown && (
        <article className="brief-page" aria-label={`${shown.label} brief for ${shown.target}`}>
          <p className="eyebrow">{shown.label}: {shown.target}</p>
          {shown.opener && <p className="brief-opener">{shown.opener}</p>}

          {shown.talking_points.length > 0 && (
            <>
              <h3>Talking points</h3>
              <ol className="brief-points">
                {shown.talking_points.map((p, i) => <li key={i}>{p.text}<Cites nums={p.cites} /></li>)}
              </ol>
            </>
          )}

          {shown.numbers.length > 0 && (
            <>
              <h3>Numbers to quote</h3>
              <dl className="brief-numbers">
                {shown.numbers.map((n, i) => (
                  <div key={i}><dt>{n.value}</dt><dd>{n.meaning}<Cites nums={n.cites} /></dd></div>
                ))}
              </dl>
            </>
          )}

          {shown.questions.length > 0 && (
            <>
              <h3>Questions you may be asked</h3>
              <dl className="brief-qa">
                {shown.questions.map((q, i) => (
                  <div key={i}><dt>{q.question}</dt><dd>{q.answer}<Cites nums={q.cites} /></dd></div>
                ))}
              </dl>
            </>
          )}

          {(shown.ask.length > 0 || shown.avoid.length > 0) && (
            <div className="brief-pair">
              {shown.ask.length > 0 && (
                <div><h3>Questions worth asking</h3><ul>{shown.ask.map((a, i) => <li key={i}>{a}</li>)}</ul></div>
              )}
              {shown.avoid.length > 0 && (
                <div><h3>Don&apos;t claim</h3><ul>{shown.avoid.map((a, i) => <li key={i}>{a}</li>)}</ul></div>
              )}
            </div>
          )}

          {shown.sources.length > 0 && (
            <details className="more brief-sources">
              <summary>The {shown.sources.length} facts behind this brief</summary>
              <ol>
                {shown.sources.map((s) => (
                  <li key={s.n} id={`brief-src-${s.n}`}>
                    {s.claim}
                    {s.quote && <q>{s.quote}</q>}
                    {s.url && <a href={s.url} target="_blank" rel="noopener noreferrer nofollow">{s.domain || "source"}</a>}
                  </li>
                ))}
              </ol>
            </details>
          )}

          <div className="btn-row">
            <button type="button" className="btn secondary" onClick={copy}>{copied ? "Copied" : "Copy as text"}</button>
            <button type="button" className="link-btn" disabled={busy} onClick={() => write(true)}>
              {busy ? "Writing again" : "Write it again"}
            </button>
          </div>
          <p className="small muted">Written by AI from the checked facts. Confirm important figures before you rely
            on them.</p>
        </article>
      )}
    </section>
  );
}

function Cites({ nums }: { nums: number[] }) {
  if (!nums.length) return null;
  return (
    <sup className="brief-cites">
      {nums.map((n, i) => (
        <span key={n}>{i > 0 && ", "}<a href={`#brief-src-${n}`} onClick={openSources}>{n}</a></span>
      ))}
    </sup>
  );
}

// the facts sit in a closed <details>; open it so the link has somewhere to land
function openSources() {
  document.querySelector<HTMLDetailsElement>(".brief-sources")?.setAttribute("open", "");
}

function asText(b: Brief): string {
  const c = (nums: number[]) => (nums.length ? ` [${nums.join(", ")}]` : "");
  const out = [`${b.label}: ${b.target}`, ""];
  if (b.opener) out.push(b.opener, "");
  if (b.talking_points.length) out.push("TALKING POINTS", ...b.talking_points.map((p, i) => `${i + 1}. ${p.text}${c(p.cites)}`), "");
  if (b.numbers.length) out.push("NUMBERS TO QUOTE", ...b.numbers.map((n) => `- ${n.value}: ${n.meaning}${c(n.cites)}`), "");
  if (b.questions.length) out.push("QUESTIONS YOU MAY BE ASKED", ...b.questions.flatMap((q) => [`Q: ${q.question}`, `A: ${q.answer}${c(q.cites)}`]), "");
  if (b.ask.length) out.push("QUESTIONS WORTH ASKING", ...b.ask.map((a) => `- ${a}`), "");
  if (b.avoid.length) out.push("DON'T CLAIM", ...b.avoid.map((a) => `- ${a}`), "");
  if (b.sources.length) out.push("SOURCES", ...b.sources.map((s) => `[${s.n}] ${s.claim}${s.url ? ` (${s.url})` : ""}`));
  return out.join("\n").trim();
}
