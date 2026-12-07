// OWNER-RUN check of the real bucket from the API's side (Cloudflare R2 or any S3-compatible store).   usage (PowerShell, from the web folder):   node scripts/r2-check.mjs [--plan] [--skip-config] [--origins https://a,https://b]
// Reads: S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY, S3_REGION (default auto), R2_CHECK_ORIGINS (comma list; default API_CORS_ORIGINS), VIDEO_RETENTION_DAYS (optional).
// --plan prints the checks and exits WITHOUT any network access. Writes only synthetic bytes, deletes what it created, prints no secret, key id, endpoint or bucket name. Exit 0 only when nothing FAILED.
// A non-https endpoint is refused unless it is loopback (127.0.0.1 / localhost), so a typo cannot send credentials in clear text.
import { CHECK_NAMES, makeRedactor, runR2Check } from "./lib/r2check.mjs";

const args = process.argv.slice(2), env = process.env;
const flag = (n) => args.includes(n);
const val = (n) => { const i = args.indexOf(n); return i >= 0 ? args[i + 1] : undefined; };
const fail = (msg) => { console.error(msg); process.exit(2); };

if (flag("--plan")) {
  console.log("r2-check plan (no network access in this mode). Checks, in order:");
  CHECK_NAMES.forEach((n, i) => console.log(`  ${String(i + 1).padStart(2)}. ${n}`));
  console.log("Needs: S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY (S3_REGION=auto); optional: R2_CHECK_ORIGINS, VIDEO_RETENTION_DAYS. Flags: --skip-config, --origins.");
  process.exit(0);
}
const missing = ["S3_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"].filter((n) => !env[n]);
if (missing.length) fail(`configuration missing: ${missing.join(", ")}  (set them in this PowerShell session only; see docs/STORAGE_READINESS.md)`);

let u;
try { u = new URL(env.S3_ENDPOINT); } catch { fail("S3_ENDPOINT is not a valid URL (expected https://<account>.r2.cloudflarestorage.com)"); }
const loopback = ["127.0.0.1", "localhost", "[::1]"].includes(u.hostname);
if (u.protocol !== "https:" && !(loopback && u.protocol === "http:")) fail("S3_ENDPOINT must be https (plain http is accepted for loopback only)");
if (u.pathname !== "/" && u.pathname !== "") fail("S3_ENDPOINT must be only https://host (no path, no bucket name)");
if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(env.S3_BUCKET)) fail("S3_BUCKET is not a valid bucket name");

const origins = (val("--origins") ?? env.R2_CHECK_ORIGINS ?? env.API_CORS_ORIGINS ?? "").split(",").map((s) => s.trim().replace(/\/$/, "")).filter(Boolean);
for (const o of origins) { try { const x = new URL(o); if (!/^https?:$/.test(x.protocol) || x.origin !== o) throw 0; } catch { fail("an origin must look like https://app.example.com (scheme and host only, no path)"); } }
let retentionDays = null;
if (env.VIDEO_RETENTION_DAYS) { retentionDays = Number(env.VIDEO_RETENTION_DAYS); if (!Number.isInteger(retentionDays) || retentionDays < 1) fail("VIDEO_RETENTION_DAYS must be a whole number of at least 1"); }

const redact = makeRedactor([env.S3_SECRET_ACCESS_KEY, env.S3_ACCESS_KEY_ID, u.host, u.hostname, env.S3_BUCKET]);
try {
  const r = await runR2Check({ endpoint: env.S3_ENDPOINT, bucket: env.S3_BUCKET, accessKeyId: env.S3_ACCESS_KEY_ID, secretAccessKey: env.S3_SECRET_ACCESS_KEY, region: env.S3_REGION || "auto", origins, retentionDays, skipConfig: flag("--skip-config") });
  process.exit(r.fail > 0 ? 1 : 0);
} catch (e) { console.error(redact(`r2-check stopped: ${e?.name ?? "Error"}`)); process.exit(1); }
