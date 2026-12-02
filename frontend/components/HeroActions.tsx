"use client";

import Link from "next/link";
import { useSession } from "./SessionProvider";

export function HeroActions({ secondary = true }: { secondary?: boolean }) {
  const { session } = useSession();
  const user = session?.user;
  const sample = session?.config.sample;
  return (
    <div className="btn-row">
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
