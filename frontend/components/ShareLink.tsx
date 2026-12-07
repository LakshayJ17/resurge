"use client";

import { useState } from "react";
import { ApiError, post } from "@/lib/api";
import { Problem } from "./RequireUser";

/** A link that lets anyone read this report without an account. Off by default; the owner turns it on, copies the
 * link, and can turn it off again (the old link then stops working for good). */
export function ShareLink({ runId, initial }: { runId: string; initial: string | null }) {
  const [path, setPath] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const url = path ? `${typeof window === "undefined" ? "" : window.location.origin}${path}` : "";

  async function set(on: boolean) {
    setBusy(true);
    setError("");
    try {
      const r = await post<{ share_url: string | null }>(`/api/analyses/${encodeURIComponent(runId)}/share`, { on });
      setPath(r.share_url);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't change sharing. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("Couldn't copy. Select the link and copy it instead.");
    }
  }

  return (
    <div className="tool">
      <h3>Share this report</h3>
      {path ? (
        <>
          <p className="small muted">Anyone with this link can read the report and download the PDF and slides, without
            an account. Your questions, meeting briefs and account stay private.</p>
          <div className="share-row">
            <input type="text" readOnly value={url} aria-label="Share link" onFocus={(e) => e.currentTarget.select()} />
            <button type="button" className="btn small" onClick={copy}>{copied ? "Copied" : "Copy link"}</button>
          </div>
          <button type="button" className="link-btn" disabled={busy} onClick={() => set(false)}>
            {busy ? "Stopping" : "Stop sharing"}
          </button>
        </>
      ) : (
        <>
          <p className="small muted">Private for now. A share link lets people read it without an account.</p>
          <button type="button" className="btn secondary small" disabled={busy} onClick={() => set(true)}>
            {busy ? "Making the link" : "Make a share link"}
          </button>
        </>
      )}
      <Problem message={error} />
    </div>
  );
}
