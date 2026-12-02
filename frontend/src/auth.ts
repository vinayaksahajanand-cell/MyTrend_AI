// Sign-in state for the app. The ONLY place that knows how users sign in: today the local development sign-in (devauth.ts, `npm run dev` only);
// for production replace the two `request` calls with Supabase Auth (signUp / signInWithPassword) and keep the same exports. The API accepts the resulting access token unchanged.
import { useSyncExternalStore } from "react";

export interface Session { token: string; expiresAt: number; email: string }
const KEY = "mytrend.session";
let session: Session | null = load();
const listeners = new Set<() => void>();

function load(): Session | null {
  try {
    const s = JSON.parse(localStorage.getItem(KEY) || "null") as Session | null;
    return s && typeof s.token === "string" && s.expiresAt * 1000 > Date.now() + 60_000 ? s : null;      // an (almost) expired token is no session
  } catch { return null; }
}
function set(s: Session | null) {
  session = s;
  try { s ? localStorage.setItem(KEY, JSON.stringify(s)) : localStorage.removeItem(KEY); } catch { /* storage unavailable: the session lasts until reload */ }
  listeners.forEach((l) => l());
}

async function request(kind: "register" | "login", body: Record<string, unknown>): Promise<Session> {
  let res: Response;
  try { res = await fetch(`/dev-auth/${kind}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }); }
  catch { throw new Error("We couldn't reach the sign-in service. Is the app running?"); }
  const data = (await res.json().catch(() => ({}))) as { error?: string; token?: string; expires_at?: number; email?: string };
  if (!res.ok || !data.token) throw new Error(data.error || "Sign-in failed. Please try again.");
  return { token: data.token, expiresAt: data.expires_at ?? 0, email: data.email ?? "" };
}

export async function signUp(email: string, password: string, adult18: boolean): Promise<void> { set(await request("register", { email, password, adult18 })); }
export async function signIn(email: string, password: string): Promise<void> { set(await request("login", { email, password })); }
export function signOut(): void { set(null); }
export function getToken(): string {
  if (!session) throw new Error("not signed in");
  return session.token;
}
export function useSession(): Session | null {
  return useSyncExternalStore((cb) => { listeners.add(cb); return () => { listeners.delete(cb); }; }, () => session);
}
