"use client";

import Link from "next/link";
import { PasswordInput } from "@/components/PasswordInput";
import { Current } from "@/components/Current";
import { useState } from "react";
import { post } from "@/lib/api";
import { Problem } from "@/components/RequireUser";

export default function OwnerSetup() {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await post("/api/owner/setup", Object.fromEntries(fields));
      setDone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Setup failed.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="wrap page light-only auth-page"><div className="auth">
    <header className="page-head"><p className="eyebrow">Owner setup</p><h1>Set owner password</h1></header>
    {done ? <p>Your password is ready. <Link href="/login?next=/admin">Log in to the admin dashboard</Link></p> :
      <form onSubmit={submit}>
        <Problem message={error} />
        <div className="field"><label htmlFor="token">One-time setup token</label>
          <PasswordInput id="token" name="token" fieldName="setup token" autoComplete="off" required maxLength={256} /></div>
        <div className="field"><label htmlFor="password">New password</label>
          <p className="hint">At least 10 characters.</p>
          <PasswordInput id="password" name="password" fieldName="new password" autoComplete="new-password" required minLength={10} maxLength={200} /></div>
        <button className="btn" disabled={busy}>{busy ? "Saving…" : "Set password"}</button>
      </form>}
  </div><Current /></div>;
}
