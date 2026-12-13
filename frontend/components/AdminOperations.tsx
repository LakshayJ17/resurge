"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, post } from "@/lib/api";
import { Problem } from "./RequireUser";

type Sample = { run_id: string; target: string } | null;
type Choices = { current: Sample; runs: string[] };

export function SampleControls() {
  const [choices, setChoices] = useState<Choices | null>(null);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<Choices>("/api/admin/sample").then(setChoices).catch((err: Error) => setError(err.message));
  }, []);

  async function update(run: string | null) {
    if (!window.confirm(run ? "Publish this report and its downloads for everyone to read?" : "Remove the public sample?")) return;
    setBusy(true);
    setError("");
    try {
      const result = await post<{ current: Sample }>("/api/admin/sample", { run_id: run });
      setChoices((previous) => previous && { ...previous, current: result.current });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the sample.");
    } finally {
      setBusy(false);
    }
  }

  return <section>
    <h3>Public sample</h3>
    <Problem message={error} />
    {choices && <>
      <p aria-live="polite">{choices.current ? <>Published: <a href="/sample">{choices.current.target}</a></> : "No report is published."}</p>
      {choices.runs.length > 0 ? (
        <div className="field"><label htmlFor="sample-run">Finished report</label>
          <select id="sample-run" value={selected} onChange={(e) => setSelected(e.target.value)}>
            <option value="">Select a report</option>
            {choices.runs.map((run) => <option key={run}>{run}</option>)}
          </select></div>
      ) : <p><Link href="/dashboard">Start an analysis</Link> to create a report you can publish here.</p>}
      <div className="btn-row">
        {choices.runs.length > 0 &&
          <button className="btn secondary small" disabled={busy || !selected} onClick={() => update(selected)}>Publish sample</button>}
        {choices.current && <button className="link-btn" disabled={busy} onClick={() => update(null)}>Remove sample</button>}
      </div>
    </>}
  </section>;
}

type Diagnostics = {
  providers: { provider: string; status: string; missing: string[]; ping?: Record<string, string> }[];
  search: Record<string, string[]>;
};

export function ProviderChecks() {
  const [results, setResults] = useState<Diagnostics | null>(null);
  const [ping, setPing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function check() {
    setBusy(true);
    setError("");
    try {
      setResults(await post<Diagnostics>(`/api/admin/diagnostics?ping=${ping}`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not check providers.");
    } finally {
      setBusy(false);
    }
  }

  return <section>
    <h3>Provider checks</h3>
    <p><label><input type="checkbox" checked={ping} onChange={(e) => setPing(e.target.checked)} /> Include model test requests (uses provider quota)</label></p>
    <button className="btn secondary small" disabled={busy} onClick={check}>{busy ? "Checking…" : "Check providers"}</button>
    <Problem message={error} />
    {results && <div aria-live="polite"><ul>{results.providers.map((p) => <li key={p.provider}>
      <b>{p.provider}</b> · {p.status}
      {p.missing.length > 0 && <span> · Missing models: {p.missing.join(", ")}</span>}
      {p.ping && <ul>{Object.entries(p.ping).map(([model, status]) => <li key={model}>{model} · {status}</li>)}</ul>}
    </li>)}</ul>
      <h4>Search backends</h4><ul>{Object.entries(results.search).map(([kind, names]) =>
        <li key={kind}>{kind} · {names.join(", ") || "None available"}</li>)}</ul>
    </div>}
  </section>;
}
