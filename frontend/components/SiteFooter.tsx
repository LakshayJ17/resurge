"use client";

import { usePathname } from "next/navigation";
import Link from "next/link";

import { useSession } from "./SessionProvider";
import { Logo } from "./Logo";

export function SiteFooter() {
  const { session } = useSession();
  if (usePathname() === "/") return (
    <footer className="site-foot">
      <div className="wrap">
        <p>
          Resurge writes its reports with AI from public web pages. Every fact is checked against its source, but
          mistakes are possible: confirm important figures before you rely on them. Not affiliated with the companies
          it researches.
        </p>
        <nav aria-label="Footer">
          <Link href="/#how">How it works</Link>
          <Link href="/privacy">Privacy</Link>
        </nav>
      </div>
    </footer>
  );

  return (
    <footer className="site-foot">
      <div className="wrap">
        <Link href="/" className="brand"><Logo />Resurge</Link>
        <p>AI can misread a source. Check the original before relying on a finding.</p>
        <nav aria-label="Footer">
          <Link href="/#how">How it works</Link>
          {session?.config.sample && <a href="/sample">Sample report</a>}
          <Link href="/#faq">FAQ</Link>
          <Link href="/privacy">Privacy</Link>
        </nav>
      </div>
    </footer>
  );
}
