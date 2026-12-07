// Sign-in state for the app. The ONLY place that knows how users sign in: today the local development sign-in (devauth.ts, `npm run dev` only);
// production: Supabase Auth (below); the API accepts the resulting access token (AUTH_JWKS_URL).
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

/** Production sign-in: Supabase Auth over its public REST API (no extra package). Configured by VITE_SUPABASE_URL (https://<ref>.supabase.co) and VITE_SUPABASE_ANON_KEY (the PUBLIC anon key, safe in a browser;
 * never the service_role key). The API verifies the access token with AUTH_JWKS_URL. Without both settings a production build cannot sign anyone in (fail closed); `npm run dev` keeps the local dev sign-in. */
const SB_URL = ((import.meta.env.VITE_SUPABASE_URL as string | undefined) || "").replace(/\/+$/, "");
const SB_KEY = (import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined) || "";

async function supabase(kind: "register" | "login", body: Record<string, unknown>): Promise<Session> {
  const url = kind === "register" ? `${SB_URL}/auth/v1/signup` : `${SB_URL}/auth/v1/token?grant_type=password`;
  const payload = kind === "register" ? { email: body.email, password: body.password, data: { adult18: body.adult18 === true } } : { email: body.email, password: body.password };
  let res: Response;
  try { res = await fetch(url, { method: "POST", headers: { "content-type": "application/json", apikey: SB_KEY }, body: JSON.stringify(payload) }); }
  catch { throw new Error("We couldn't reach the sign-in service. Please try again."); }
  const d = (await res.json().catch(() => ({}))) as { access_token?: string; expires_at?: number; expires_in?: number; user?: { email?: string }; email?: string; msg?: string; error_description?: string };
  if (res.ok && !d.access_token && kind === "register") throw new Error("Account created. Please confirm your email address (check your inbox), then sign in.");
  if (!res.ok || !d.access_token) throw new Error(kind === "login" ? "Email or password is not correct." : (d.msg || d.error_description || "Sign-up failed. Please try again."));
  return { token: d.access_token, expiresAt: d.expires_at ?? Math.floor(Date.now() / 1000) + (d.expires_in ?? 3600), email: d.user?.email ?? d.email ?? String(body.email ?? "") };
}

async function request(kind: "register" | "login", body: Record<string, unknown>): Promise<Session> {
  if (SB_URL && SB_KEY) return supabase(kind, body);
  if (!import.meta.env.DEV) throw new Error("Sign-in is not available yet: it has not been configured for this app.");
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
