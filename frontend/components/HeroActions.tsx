"use client";

import Link from "next/link";
import { useSession } from "./SessionProvider";

export function HeroActions({ secondary = true }: { secondary?: boolean }) {
  const { session, loading } = useSession();
  const user = session?.user;
  const sample = session?.config.sample;
  return (
    // While the login state loads, the buttons keep their space but stay invisible, so they don't flash the wrong set
    <div className={loading ? "btn-row pending" : "btn-row"} aria-hidden={loading || undefined}>
      {user
        ? <Link className="btn" href="/dashboard">Start a new analysis</Link>
        : <Link className="btn" href="/signup">Start free research</Link>}
      {/* a page the server sends (not part of this app), so a plain link */}
      {sample
        ? <a className="btn secondary" href="/sample" title={`A full report Resurge made on ${sample}`}>See a sample report</a>
        : secondary && <a className="btn secondary" href="#how">How it works</a>}
    </div>
  );
}
