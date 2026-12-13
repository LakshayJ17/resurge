"use client";

import Link from "next/link";
import { Arrow } from "./Logo";
import { useSession } from "./SessionProvider";

export function HeroActions() {
  const { session } = useSession();
  const sample = session?.config.sample;
  return (
    <div className="btn-row">
      {sample && <a className="btn" href="/sample">See sample report <Arrow /></a>}
      <Link className={sample ? "btn secondary" : "btn"} href={session?.user ? "/dashboard" : "#start"}>
        Start research
      </Link>
    </div>
  );
}
