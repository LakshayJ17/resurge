"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { post } from "@/lib/api";
import type { Session } from "@/lib/types";
import { Logo } from "./Logo";
import { useSession } from "./SessionProvider";
import { ThemeToggle } from "./ThemeToggle";

export function SiteHeader() {
  const { session, setSession, loading } = useSession();
  const router = useRouter();
  const path = usePathname();
  const user = session?.user;
  const here = (href: string) => (path === href ? "page" : undefined);

  async function logout() {
    try {
      await post("/api/logout");
    } finally {
      if (session) setSession({ ...session, user: null } as Session);
      router.push("/");
    }
  }

  return (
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
}
