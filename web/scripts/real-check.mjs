// Offline readiness check for REAL generation (API connected to the GPU worker through the shared database and bucket). It contacts NOTHING (no database, no bucket, no RunPod):
// it only reads the environment and the two template files, and prints what is missing. Values are never printed (names and counts only).
//   node --env-file=<your real-mode env file> scripts/real-check.mjs        (exit 0 = nothing missing, 1 = something missing)
import { existsSync, readFileSync } from "node:fs";

const e = process.env;
const problems = [], notes = [];
const need = (name, why) => { if (!e[name]) problems.push(`${name} is not set (${why})`); };

if (e.NODE_ENV && e.NODE_ENV !== "production") notes.push(`NODE_ENV is "${e.NODE_ENV}": real mode runs as production (next build + next start); set NODE_ENV=production in the real env file`);
// --- things that would silently keep the API in simulation / dev mode
if (e.API_STORE) problems.push("API_STORE is set: it selects the in-memory SIMULATION store; remove it (the real store is DATABASE_URL_API)");
if (e.DEV_SIMULATE_SPEED || e.DEV_SAMPLE_VIDEO || e.DEV_SIMULATE_FAILURES) problems.push("DEV_SIMULATE_* is set: development simulation settings must not be present in real mode");
if ((e.STORAGE_DRIVER || "s3") !== "s3") problems.push("STORAGE_DRIVER must be s3 (the GPU worker cannot read a folder on this computer)");
if (e.AUTH_ALLOW_ANONYMOUS === "1") problems.push("AUTH_ALLOW_ANONYMOUS=1: anonymous sign-ins must stay refused");
// --- authentication: real users come from Supabase Auth (asymmetric keys through the JWKS URL)
need("AUTH_ISSUER", "the Supabase Auth issuer, https://<project>.supabase.co/auth/v1");
if (!e.AUTH_JWKS_URL && !e.AUTH_JWT_SECRET) problems.push("neither AUTH_JWKS_URL nor AUTH_JWT_SECRET is set (Supabase Auth: the JWKS URL, or the project's JWT secret)");
if (e.AUTH_JWKS_URL && e.AUTH_JWT_SECRET) problems.push("both AUTH_JWKS_URL and AUTH_JWT_SECRET are set: exactly one is allowed");
// --- shared job database and storage (the worker needs the same ones: see docs/REAL_GENERATION_RUNBOOK.md)
need("DATABASE_URL_API", "the mytrend_api role connection string, infra/sql/007_api.sql");
for (const n of ["S3_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"]) need(n, "the same bucket the worker uses");
need("API_CORS_ORIGINS", "exact origins of the app, never *");
if ((e.API_CORS_ORIGINS || "").split(",").some((o) => o.trim() === "*")) problems.push("API_CORS_ORIGINS contains *");
// --- templates: the worker's registry + the display catalog
const reg = e.TEMPLATE_REGISTRY_PATH, cat = e.CATALOG_PATH;
if (!reg || !existsSync(reg)) problems.push("TEMPLATE_REGISTRY_PATH is not set or the file does not exist (the registry file the worker loads)");
if (!cat || !existsSync(cat)) problems.push("CATALOG_PATH is not set or the file does not exist (titles, previews, two-person slot labels)");
if (reg && cat && existsSync(reg) && existsSync(cat)) {
  try {
    const r = JSON.parse(readFileSync(reg, "utf8")), c = JSON.parse(readFileSync(cat, "utf8"));
    const list = Array.isArray(r.templates) ? r.templates : Object.values(r.templates ?? {});
    const active = list.filter((t) => t && t.active !== false);
    notes.push(`registry: ${active.length} template(s)`);
    for (const t of active) {
      const d = c.templates?.[t.id];
      if (!d) problems.push(`template ${t.id}: no entry in the catalog (no title, so the app cannot show it)`);
      else {
        if (!d.title) problems.push(`template ${t.id}: catalog has no title`);
        if (!d.preview_url) notes.push(`template ${t.id}: no preview_url (the app shows a placeholder)`);
        if (Number(t.faces) === 2 && !(Array.isArray(d.slot_labels) && d.slot_labels.length === 2)) problems.push(`template ${t.id}: two-person template without two slot_labels in the catalog`);
      }
      if (/^mock_/.test(String(t.id))) problems.push(`template ${t.id}: a mock template is in the real registry`);
    }
    if (active.length === 0) problems.push("the registry has no active template");
  } catch { problems.push("the registry or the catalog is not valid JSON"); }
}

console.log(problems.length === 0 ? "REAL MODE: nothing missing in the configuration (nothing was contacted; this does not prove the services work)." : `REAL MODE: NOT READY, ${problems.length} problem(s):`);
for (const p of problems) console.log("  - " + p);
for (const n of notes) console.log("  note: " + n);
process.exit(problems.length ? 1 : 0);
