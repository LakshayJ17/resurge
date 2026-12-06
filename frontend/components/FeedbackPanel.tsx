"use client";

import { useState } from "react";
import { ApiError, post } from "@/lib/api";
import type { Feedback, FeedbackOption } from "@/lib/types";
import { Problem } from "./RequireUser";

type Props = {
  runId: string;
  saved: Feedback | null;
  options: FeedbackOption[];
};

function Thumb({ down = false }: { down?: boolean }) {
  return (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" style={down ? { transform: "rotate(180deg)" } : undefined}>
      <path d="M7 10v11H3V10h4zm0 0 4-8a3 3 0 0 1 3 3v4h6a2 2 0 0 1 2 2.3l-1.4 8A2 2 0 0 1 18.6 21H7" />
    </svg>
  );
}

/** Thumbs up or down on a finished report, with optional reasons and a comment. The person's ratings shape their
 * next reports (the Client Success Manager turns them into preferences for the writers). */
export function FeedbackPanel({ runId, saved, options }: Props) {
  const [current, setCurrent] = useState<Feedback | null>(saved);
  const [editing, setEditing] = useState(!saved);
  const [rating, setRating] = useState<1 | -1 | null>(saved?.rating ?? null);
  const [reasons, setReasons] = useState<string[]>(saved?.reasons ?? []);
  const [comment, setComment] = useState(saved?.comment ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const label = (key: string) => options.find((o) => o.key === key)?.label ?? key;

  function choose(r: 1 | -1) {
    if (r !== rating) setReasons([]); // reasons belong to one side
    setRating(r);
  }

  function toggle(key: string) {
    setReasons((rs) => (rs.includes(key) ? rs.filter((k) => k !== key) : [...rs, key]));
  }

  async function save() {
    if (!rating) return;
    setBusy(true);
    setError("");
    try {
      const fb = await post<Feedback>(`/api/analyses/${encodeURIComponent(runId)}/feedback`, { rating, reasons, comment });
      setCurrent(fb);
      setEditing(false);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't save your feedback.");
    } finally {
      setBusy(false);
    }
  }

  if (current && !editing) {
    return (
      <section aria-labelledby="fb-title" className="feedback">
        <h2 id="fb-title" className="feedback-title">Thanks for your feedback</h2>
        <p className="small">
          You found this report {current.rating > 0 ? "useful" : "not useful"}
          {current.reasons.length > 0 && <>: {current.reasons.map(label).join(", ").toLowerCase()}</>}.
          {" "}Your next analyses will take it into account.{" "}
          <button type="button" className="link-btn" onClick={() => setEditing(true)}>Change</button>
        </p>
      </section>
    );
  }

  const shown = options.filter((o) => rating !== null && o.positive === (rating > 0));
  return (
    <section aria-labelledby="fb-title" className="feedback">
      <h2 id="fb-title" className="feedback-title">Was this report useful?</h2>
      <p className="small muted">Your answer shapes your next reports: the writers get a few preferences from it.</p>
      <div className="thumbs" role="group" aria-label="Rate this report">
        <button type="button" className="thumb" aria-pressed={rating === 1} onClick={() => choose(1)}>
          <Thumb /> Useful
        </button>
        <button type="button" className="thumb" aria-pressed={rating === -1} onClick={() => choose(-1)}>
          <Thumb down /> Not useful
        </button>
      </div>
      {rating !== null && (
        <>
          <fieldset className="chips">
            <legend className="small">{rating > 0 ? "What worked? (optional)" : "What was wrong? (optional)"}</legend>
            {shown.map((o) => (
              <label key={o.key} className="chip">
                <input type="checkbox" checked={reasons.includes(o.key)} onChange={() => toggle(o.key)} />
                <span>{o.label}</span>
              </label>
            ))}
          </fieldset>
          <div className="field">
            <label htmlFor="fb-comment">Anything else? <span className="muted">(optional)</span></label>
            <textarea id="fb-comment" rows={3} maxLength={500} value={comment} onChange={(e) => setComment(e.target.value)}
              placeholder={rating > 0 ? "For example: the pricing comparison saved me hours" : "For example: I needed more on enterprise plans"} />
          </div>
          <Problem message={error} />
          <div className="btn-row">
            <button type="button" className="btn" disabled={busy} onClick={save}>{busy ? "Saving" : "Send feedback"}</button>
            {current && <button type="button" className="btn secondary" onClick={() => setEditing(false)}>Cancel</button>}
          </div>
        </>
      )}
    </section>
  );
}
