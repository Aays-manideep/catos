import { createContext, useContext, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ACTING_AS_KEY, api } from "../lib/api";
import { pollEvery } from "../lib/queries";
import { remember } from "../lib/storage";
import type { DevUser, Me, Permission, Summary } from "../lib/types";

// Who is signed in, what they may do, and the summary numbers. Every page reads this.
interface Session {
  me: Me | null;
  meError: string | null;
  loading: boolean;
  hasAccess: boolean;
  summary: Summary | null;
  allowed: (p: Permission) => boolean;
  moduleOn: (name: string) => boolean;
  devUsers: DevUser[];
  switchTo: (email: string) => Promise<void>;
}
const SessionContext = createContext<Session | null>(null);
export function useSession(): Session {
  const s = useContext(SessionContext);
  if (!s) throw new Error("useSession outside SessionProvider");
  return s;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const poll = pollEvery(qc);
  const meQ = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/api/me"), refetchInterval: poll });
  const me = meQ.data ?? null;
  const hasAccess = (me?.roles.length ?? 0) > 0;
  const summaryQ = useQuery({ queryKey: ["summary"], queryFn: () => api<Summary>("/api/summary"), enabled: hasAccess, refetchInterval: poll });
  const devQ = useQuery({ queryKey: ["devUsers"], queryFn: () => api<DevUser[]>("/api/dev/users"), enabled: me?.auth_mode === "dev" });

  const value: Session = {
    me,
    meError: meQ.error ? meQ.error.message : null,
    loading: meQ.isLoading || (hasAccess && summaryQ.isLoading),
    hasAccess,
    summary: summaryQ.data ?? null,
    allowed: (p) => !!me?.permissions?.[p],
    moduleOn: (name) => (summaryQ.data?.modules ?? []).some(m => m.name === name),
    devUsers: devQ.data ?? [],
    switchTo: async (email) => {
      remember.set(ACTING_AS_KEY, email);
      // Forget the previous person's data, learn the new person's roles first, then pages reload what they may see.
      qc.removeQueries({ predicate: q => q.queryKey[0] !== "me" });
      await qc.refetchQueries({ queryKey: ["me"] });
    },
  };
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
