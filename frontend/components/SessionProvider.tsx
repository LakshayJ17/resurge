"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Session } from "@/lib/types";

type Ctx = {
  session: Session | null; // null while loading
  error: string;
  loading: boolean; // the login state isn't known yet: show neither the logged-in nor the logged-out controls
  refresh: () => Promise<Session | null>;
  setSession: (s: Session) => void;
};

const SessionContext = createContext<Ctx>({
  session: null, error: "", loading: true, refresh: async () => null, setSession: () => {},
});

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    try {
      const s = await api<Session>("/api/session");
      setSession(s);
      setError("");
      return s;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Can't reach the server.");
      return null;
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const loading = session === null && !error; // if the check fails, fall back to the logged-out controls
  return (
    <SessionContext.Provider value={{ session, error, loading, refresh, setSession }}>{children}</SessionContext.Provider>
  );
}

export const useSession = () => useContext(SessionContext);
