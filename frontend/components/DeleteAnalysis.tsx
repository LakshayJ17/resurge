"use client";

import { useState } from "react";
import { post } from "@/lib/api";

/** Delete one analysis and its report, chat and files. Two steps, in place: "Delete", then "Delete for good" or
 * "Keep". A running analysis is stopped first. */
export function DeleteAnalysis({ runId, target, onDeleted }: { runId: string; target: string; onDeleted: () => void }) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function remove() {
    setBusy(true);
    setError("");
    try {
      await post(`/api/analyses/${encodeURIComponent(runId)}/delete`);
      onDeleted();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't delete it. Please try again.");
      setBusy(false);
    }
  }

  if (!asking) {
    return (
      <button type="button" className="link-btn del-btn" onClick={() => setAsking(true)}
        aria-label={`Delete the analysis of ${target}`}>Delete</button>
    );
  }
  return (
    <span className="del-confirm" role="group" aria-label={`Delete the analysis of ${target}?`}>
      <span className="small">Delete the report, chat and files?</span>
      <button type="button" className="btn small danger" onClick={remove} disabled={busy}>
        {busy ? "Deleting" : "Delete for good"}
      </button>
      <button type="button" className="link-btn" onClick={() => setAsking(false)} disabled={busy}>Keep</button>
      {error && <span className="small state-failed" role="alert">{error}</span>}
    </span>
  );
}
