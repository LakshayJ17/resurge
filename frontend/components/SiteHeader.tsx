"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { post } from "@/lib/api";
import type { Session } from "@/lib/types";
import { useEffect, useRef, useState } from "react";
import { Icon } from "./Icon";
import { Logo } from "./Logo";
import { useSession } from "./SessionProvider";
import { ThemeToggle } from "./ThemeToggle";

export function SiteHeader() {
  const { session, setSession, loading } = useSession();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const router = useRouter();
  const path = usePathname();
  const user = session?.user;
  const [handoff, setHandoff] = useState("");
  useEffect(() => {
    const next = new URLSearchParams(window.location.search).get("next");
    setHandoff(next === "/dashboard?draft=1" ? "?next=" + encodeURIComponent(next) : "");
  }, [path]);
  const authLink = (mobile = false) => {
    const login = path !== "/login" || !session?.config.signup_open;
    return <Link className={mobile ? "btn small mobile-cta" : "btn small"} href={(login ? "/login" : "/signup") + handoff}>
      {login ? "Sign in" : "Create account"}
    </Link>;
  };
  const here = (href: string) => (path === href ? "page" : undefined);

  async function logout() {
    try {
      await post("/api/logout");
    } finally {
      if (session) setSession({ ...session, user: null } as Session);
      router.push("/");
    }
  }

  if (path === "/") return (
    <header className="site-head">
      <div className="wrap">
        <Link className="brand" href="/">
          <Logo />
          Resurge
        </Link>
        <div className="head-end">
          {/* hidden (but holding its space) until the login state is known, so it doesn't flash "Sign up" */}
          <nav className={loading ? "nav pending" : "nav"} aria-label="Main" aria-hidden={loading || undefined}>
            {user ? (
              <>
                <Link href="/dashboard" aria-current={here("/dashboard")}>New analysis</Link>
                {user.admin_url && <Link href={user.admin_url} aria-current={here(user.admin_url)} className="hide-sm">Admin</Link>}
                <Link href="/account" aria-current={here("/account")} className="hide-sm">Account</Link>
                <button className="link-btn" type="button" onClick={logout}>Log out</button>
              </>
            ) : (
              <>
                <Link href="/#report" className="hide-sm">Inside the report</Link>
                <Link href="/#how" className="hide-sm">How it works</Link>
                <Link href="/login" aria-current={here("/login")}>Log in</Link>
                <Link href="/signup" className="btn small">Sign up</Link>
              </>
            )}
          </nav>
          <ThemeToggle />
        </div>
      </div>
    </header>
  );

  return (
    <header className={user ? "site-head signed" : "site-head"} onKeyDown={(e) => {
      if (open && e.key === "Escape") { setOpen(false); trigger.current?.focus(); }
    }} onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}>
      <div className="wrap">
        <Link className="brand" href="/" onClick={() => setOpen(false)}><Logo />Resurge</Link>
        <div className={loading ? "head-end pending" : "head-end"}>
          {!user && authLink(true)}
          <button type="button" className="menu-toggle" aria-label={open ? "Close menu" : "Open menu"} ref={trigger}
            aria-expanded={open} aria-controls="navigation" onClick={() => setOpen(!open)}>
            <svg width="22" height="22" viewBox="0 0 22 22" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d={open ? "M4 4l14 14M4 18 18 4" : "M1 6h20M1 15h20"} />
            </svg>
          </button>
          <nav id="navigation" className={open ? "nav open" : "nav"} aria-label="Main" onClick={() => setOpen(false)}>
            {user ? <>
              <Link href="/dashboard" aria-current={here("/dashboard")}><Icon name="workspace" />Workspace</Link>
              {user.admin_url && <Link href={user.admin_url} aria-current={here(user.admin_url)}><Icon name="admin" />Admin</Link>}
              <Link href="/account" aria-current={here("/account")}>
                <span className="initial" aria-hidden="true">{user.email.charAt(0).toUpperCase()}</span>Account
              </Link>
              <button className="link-btn" type="button" onClick={logout}><Icon name="exit" />Log out</button>
            </> : <>
              <div className="nav-center">
                <Link href="/#how">How it works</Link>
                {session?.config.sample && <a href="/sample">Sample report</a>}
                <Link href="/#faq">FAQ</Link>
              </div>
              {authLink()}
            </>}
          </nav>
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}
