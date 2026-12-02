// LOCAL DEVELOPMENT SIGN-IN (registration + login) until a real identity provider (Supabase Auth) exists. It is a Vite dev-server plugin: it runs only under `npm run dev`
// (apply: "serve"), is absent from `vite build`, and refuses to run if the API's .env.local says NODE_ENV=production.
// It does NOT weaken the API: the API still verifies signature, issuer, audience, expiry and role exactly as before. This plugin only does what `npm run token` does
// (sign a 12 h token with the local AUTH_JWT_SECRET from ../web/.env.local) after checking an email + password against a local test-account file (scrypt-hashed, git-ignored).
// A real user's token comes from Supabase Auth; swap `src/auth.ts` for the Supabase client then and delete this file.
import { randomBytes, randomUUID, scryptSync, timingSafeEqual } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import type { IncomingMessage, ServerResponse } from "node:http";
import path from "node:path";
import { SignJWT } from "jose";
import type { Plugin } from "vite";

interface User { id: string; email: string; salt: string; hash: string; adult18: true; created: number }
const root = path.resolve(import.meta.dirname);
const STORE_DIR = process.env.MYTREND_DEVAUTH_DIR || path.join(root, ".devauth");
const STORE = path.join(STORE_DIR, "users.json");
const EMAIL_RE = /^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{2,}$/;

export function parseEnv(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const raw of text.split(/\r?\n/)) {
    const l = raw.trim(); const i = l.indexOf("=");
    if (!l || l.startsWith("#") || i <= 0) continue;
    let v = l.slice(i + 1).trim();
    if (/^(".*"|'.*')$/.test(v)) v = v.slice(1, -1);
    out[l.slice(0, i).trim()] = v;
  }
  return out;
}
function loadUsers(): User[] { try { return JSON.parse(readFileSync(STORE, "utf8")); } catch { return []; } }
function saveUsers(u: User[]) { mkdirSync(STORE_DIR, { recursive: true }); writeFileSync(STORE, JSON.stringify(u, null, 2)); }
const hashPw = (pw: string, salt: string) => scryptSync(pw, salt, 32).toString("hex");

function apiAuthSettings(): { secret: string; issuer: string; audience: string } | string {
  const f = process.env.MYTREND_API_ENV || path.resolve(root, "..", "web", ".env.local");
  if (!existsSync(f)) return "web/.env.local not found: run `npm run setup:local` in web/ first";
  const e = parseEnv(readFileSync(f, "utf8"));
  if (e.NODE_ENV === "production") return "refused: the API's .env.local says production";
  if (!e.AUTH_JWT_SECRET || e.AUTH_JWT_SECRET.length < 32 || !e.AUTH_ISSUER) return "web/.env.local has no usable AUTH_JWT_SECRET / AUTH_ISSUER";
  return { secret: e.AUTH_JWT_SECRET, issuer: e.AUTH_ISSUER, audience: e.AUTH_AUDIENCE || "authenticated" };
}
async function mintFor(userId: string): Promise<{ token: string; expires_at: number } | string> {
  const s = apiAuthSettings();
  if (typeof s === "string") return s;
  const exp = Math.floor(Date.now() / 1000) + 12 * 3600;
  const token = await new SignJWT({ role: "authenticated" }).setProtectedHeader({ alg: "HS256" }).setSubject(userId).setIssuer(s.issuer).setAudience(s.audience).setIssuedAt().setExpirationTime(exp).sign(new TextEncoder().encode(s.secret));
  return { token, expires_at: exp };
}
function readJson(req: IncomingMessage): Promise<Record<string, unknown>> {
  return new Promise((resolve) => {
    let b = "";
    req.on("data", (d) => { b += d; if (b.length > 10_000) req.destroy(); });
    req.on("end", () => { try { resolve(JSON.parse(b)); } catch { resolve({}); } });
  });
}
function send(res: ServerResponse, status: number, body: unknown) {
  res.statusCode = status; res.setHeader("content-type", "application/json"); res.setHeader("cache-control", "no-store"); res.end(JSON.stringify(body));
}

/** Pure request handling, exported for tests. */
export async function handleAuth(kind: "register" | "login", body: Record<string, unknown>): Promise<{ status: number; body: unknown }> {
  const email = typeof body.email === "string" ? body.email.trim().toLowerCase() : "";
  const password = typeof body.password === "string" ? body.password : "";
  if (!EMAIL_RE.test(email)) return { status: 400, body: { error: "Enter a valid email address." } };
  const users = loadUsers();
  let user = users.find((u) => u.email === email);
  if (kind === "register") {
    if (password.length < 8) return { status: 400, body: { error: "Choose a password of at least 8 characters." } };
    if (body.adult18 !== true) return { status: 400, body: { error: "You must confirm that you are 18 or older." } };     // the 18+ restriction applies to the account too
    if (user) return { status: 409, body: { error: "This email is already registered. Sign in instead." } };
    const salt = randomBytes(16).toString("hex");
    user = { id: randomUUID(), email, salt, hash: hashPw(password, salt), adult18: true, created: Date.now() };
    users.push(user); saveUsers(users);
  } else {
    const ok = !!user && timingSafeEqual(Buffer.from(hashPw(password, user.salt), "hex"), Buffer.from(user.hash, "hex"));
    if (!user || !ok) return { status: 401, body: { error: "Wrong email or password." } };
  }
  const t = await mintFor(user.id);
  if (typeof t === "string") return { status: 503, body: { error: `Local sign-in is not set up: ${t}` } };
  return { status: 200, body: { ...t, email: user.email } };
}

export function devAuth(): Plugin {
  return {
    name: "mytrend-dev-auth",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use("/dev-auth", async (req, res) => {
        const kind = (req.url ?? "").replace(/^\/+/, "").split("?")[0];
        if (req.method !== "POST" || (kind !== "register" && kind !== "login")) return send(res, 404, { error: "not found" });
        const r = await handleAuth(kind, await readJson(req));
        send(res, r.status, r.body);
      });
    },
  };
}
