"use client";

import { useState } from "react";
import { post } from "@/lib/api";

/** Delete one analysis and its report, chat and files, or, while it is queued or running (`live`), stop it and erase
 * it. Two steps, in place: "Delete" or "Stop", then confirm or keep. */
export function DeleteAnalysis({ runId, target, onDeleted, live = false }:
  { runId: string; target: string; onDeleted: () => void; live?: boolean }) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function remove() {
    setBusy(true);
    setError("");
    try {
      await post(`/api/analyses/${encodeURIComponent(runId)}/${live ? "stop" : "delete"}`);
      onDeleted();
    } catch (e) {
      setError(e instanceof Error ? e.message : `Couldn't ${live ? "stop" : "delete"} it. Please try again.`);
      setBusy(false);
    }
  }

  if (!asking) {
    return (
      <button type="button" className="link-btn del-btn" onClick={() => setAsking(true)}
        aria-label={`${live ? "Stop" : "Delete"} the analysis of ${target}`}>{live ? "Stop" : "Delete"}</button>
    );
  }
  return (
    <span className="del-confirm" role="group" aria-label={`${live ? "Stop" : "Delete"} the analysis of ${target}?`}>
      <span className="small">
        {live ? "Stop it and erase everything it found? Nothing is kept." : "Delete the report, chat and files?"}
      </span>
      <button type="button" className="btn small danger" onClick={remove} disabled={busy}>
        {busy ? (live ? "Stopping" : "Deleting") : (live ? "Stop and erase" : "Delete for good")}
      </button>
      <button type="button" className="link-btn" onClick={() => setAsking(false)} disabled={busy}>
        {live ? "Keep going" : "Keep"}
      </button>
      {error && <span className="small state-failed" role="alert">{error}</span>}
    </span>
  );
}
