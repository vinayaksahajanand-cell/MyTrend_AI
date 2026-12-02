// Prints a signed access token for LOCAL development and the no-GPU staging, using the same AUTH_* settings the API verifies with.
//   npm run --silent token [user-id] [--no-check]      (--silent: npm's own banner lines would otherwise be printed before the token)
// stdout is the TOKEN ONLY (safe to capture: `$t = npm run --silent token`). Everything else goes to stderr: the key fingerprint, warnings, and a check of the token against the running
// server (API_BASE_URL, default http://localhost:8787). Exit code 0 normally, 3 when a running server REJECTS the token (it then explains the likely cause), 2 on bad usage.
// Secrets are never printed (fingerprints only). Refused when NODE_ENV=production. A real user's token comes from Supabase Auth, never from this script.
import { createHash, randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { SignJWT } from "jose";

if (process.env.NODE_ENV === "production") { console.error("refused in production"); process.exit(2); }
const args = process.argv.slice(2);
const noCheck = args.includes("--no-check");
const sub = args.find((a) => !a.startsWith("--")) || randomUUID();
const { AUTH_ISSUER, AUTH_JWT_SECRET, AUTH_AUDIENCE = "authenticated" } = process.env;
if (!AUTH_ISSUER || !AUTH_JWT_SECRET || AUTH_JWT_SECRET.length < 32) { console.error("set AUTH_ISSUER and AUTH_JWT_SECRET (at least 32 characters), normally through web/.env.local (npm run setup:local)"); process.exit(2); }
if (!/^[A-Za-z0-9_-]{1,64}$/.test(sub)) { console.error("user id must match [A-Za-z0-9_-]{1,64}"); process.exit(2); }
const fp = (s) => (s ? createHash("sha256").update(s).digest("hex").slice(0, 10) : "(unset)");

const token = await new SignJWT({ role: "authenticated" }).setProtectedHeader({ alg: "HS256" }).setSubject(sub).setIssuer(AUTH_ISSUER).setAudience(AUTH_AUDIENCE).setIssuedAt().setExpirationTime("12h").sign(new TextEncoder().encode(AUTH_JWT_SECRET));
console.log(token);                                                                  // stdout: the token and nothing else

const err = (m) => console.error(m);
err(`[token] minted for user ${sub} with key fingerprint ${fp(AUTH_JWT_SECRET)}, issuer ${AUTH_ISSUER}, audience ${AUTH_AUDIENCE} (valid 12 h)`);

// A variable set in THIS shell silently wins over .env.local (for this script and for Next): say so.
try {
  const file = Object.fromEntries(readFileSync(".env.local", "utf8").split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith("#") && l.includes("=")).map((l) => [l.slice(0, l.indexOf("=")).trim(), l.slice(l.indexOf("=") + 1).trim()]));
  for (const k of ["AUTH_JWT_SECRET", "AUTH_ISSUER", "AUTH_AUDIENCE"]) {
    if (file[k] !== undefined && process.env[k] !== file[k]) err(`[token] WARNING: ${k} is set in THIS shell and overrides web/.env.local (${k === "AUTH_JWT_SECRET" ? `shell fingerprint ${fp(process.env[k])}, file fingerprint ${fp(file[k])}` : "the values differ"}). Clear it (PowerShell: Remove-Item Env:${k}) unless that is what you want.`);
  }
} catch { /* no .env.local in this folder */ }

if (!noCheck) {
  const base = (process.env.API_BASE_URL || `http://localhost:${process.env.PORT || 8787}`).replace(/\/+$/, "");
  let status = 0;
  try { status = (await fetch(base + "/v1/templates", { headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(30000) })).status; }
  catch { err(`[token] no server answered at ${base}: the token was not checked (start it with: npm run dev).`); process.exit(0); }
  if (status === 200) err(`[token] verified: the server at ${base} accepts this token.`);
  else if (status === 401) {
    err(`[token] REJECTED: the server at ${base} answered 401 for this token (key fingerprint ${fp(AUTH_JWT_SECRET)}), so the server verifies with different AUTH settings.\n`
      + "  Most likely cause: the server was started from a terminal where AUTH_JWT_SECRET (or AUTH_ISSUER) was ALREADY set; such a variable always wins over web/.env.local, so the server ignores the file.\n"
      + "  1. Look at the server's terminal: at start-up it prints \"[mytrend-api] auth: HS256 key fingerprint ...\" (and a WARNING when the environment overrides the file). Compare it with the fingerprint above.\n"
      + "  2. Stop the server, clear the variables in THAT terminal (PowerShell: Remove-Item Env:AUTH_JWT_SECRET,Env:AUTH_ISSUER -ErrorAction SilentlyContinue), start it again with: npm run dev\n"
      + "  3. Another possibility: an OLD server is still running (Next allows one dev server per project: a second `npm run dev` exits and the old process keeps answering). Stop it first (taskkill /PID <pid> /F).\n"
      + `  Settings this token was signed with: AUTH_JWT_SECRET fingerprint ${fp(AUTH_JWT_SECRET)}, AUTH_ISSUER ${AUTH_ISSUER}, AUTH_AUDIENCE ${AUTH_AUDIENCE} (a warning above says when one of them comes from your shell instead of .env.local).`);
    process.exit(3);
  } else err(`[token] the server at ${base} answered HTTP ${status} to the check (not 200 or 401): the token was not verified.`);
}
