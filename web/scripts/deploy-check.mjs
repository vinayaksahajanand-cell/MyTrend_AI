#!/usr/bin/env node
// Offline pre-deployment check of the API's production environment file. Reads the file, prints NAMES and problems only (never a value), contacts NOTHING.
//   node scripts/deploy-check.mjs --env-file /etc/mytrend/api.env
import { existsSync, readFileSync, statSync } from "node:fs";
const i = process.argv.indexOf("--env-file");
if (i < 0 || !process.argv[i + 1]) { console.error("usage: deploy-check.mjs --env-file <file>"); process.exit(2); }
const file = process.argv[i + 1];
if (!existsSync(file)) { console.error("env file not found"); process.exit(2); }
const env = {};
for (const line of readFileSync(file, "utf8").split(/\r?\n/)) {
  const m = /^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/.exec(line);
  if (m && !line.trim().startsWith("#")) env[m[1]] = m[2].replace(/^["']|["']$/g, "");
}
const bad = [], warn = [];
const need = (k) => { if (!env[k] || /^<.*>$/.test(env[k]) || /<[^>]+>/.test(env[k])) bad.push(`${k} is missing or still a placeholder`); return env[k]; };
if (env.NODE_ENV !== "production") bad.push("NODE_ENV must be production");
need("AUTH_ISSUER"); need("CONSENT_WORDING_VERSION");
// exactly one key setup: AUTH_JWT_SECRET (partner-only API: a random secret nobody holds) OR AUTH_JWKS_URL (browser app: end users sign in with Supabase Auth)
const hasJwks = !!env.AUTH_JWKS_URL && !/<[^>]+>/.test(env.AUTH_JWKS_URL), hasSecret = !!env.AUTH_JWT_SECRET && !/<[^>]+>/.test(env.AUTH_JWT_SECRET);
if (hasJwks && hasSecret) bad.push("set exactly one of AUTH_JWT_SECRET or AUTH_JWKS_URL");
else if (!hasJwks && !hasSecret) bad.push("set AUTH_JWT_SECRET (partner-only) or AUTH_JWKS_URL (browser app with Supabase Auth)");
if (hasSecret && env.AUTH_JWT_SECRET.length < 32) bad.push("AUTH_JWT_SECRET must be at least 32 characters");
if (hasJwks) {
  if (!/^https:\/\//.test(env.AUTH_JWKS_URL)) bad.push("AUTH_JWKS_URL must be https://");
  if (!/^https:\/\//.test(env.AUTH_ISSUER || "")) bad.push("AUTH_ISSUER must be https:// (Supabase: https://<project-ref>.supabase.co/auth/v1)");
  if (!(env.API_CORS_ORIGINS || "").split(",").some((o) => /^https:\/\/[^/*]+$/.test(o.trim()))) bad.push("a browser app needs API_CORS_ORIGINS=<the exact https origin of the frontend>");
}
if (env.AUTH_ALLOW_ANONYMOUS && env.AUTH_ALLOW_ANONYMOUS !== "0") bad.push("AUTH_ALLOW_ANONYMOUS must be 0 in production");
const db = need("DATABASE_URL_API");
if (db && !/^postgres(ql)?:\/\//.test(db)) bad.push("DATABASE_URL_API must be a postgresql:// URL");
else if (db && !/sslmode=(require|verify-full|verify-ca)/.test(db)) warn.push("DATABASE_URL_API has no sslmode=require (TLS) setting");
if (db && /\/\/(postgres|service_role)[:.@]/.test(db)) bad.push("DATABASE_URL_API must use the least-privilege role mytrend_api, not postgres/service_role");
if (env.DB_PROVIDER && env.DB_PROVIDER !== "postgres") bad.push("DB_PROVIDER must be postgres (or unset) in production");
if ((env.STORAGE_DRIVER || "s3") !== "s3") bad.push("STORAGE_DRIVER must be s3 in production");
for (const k of ["S3_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"]) need(k);
if (env.S3_ENDPOINT && !/^https:\/\//.test(env.S3_ENDPOINT)) bad.push("S3_ENDPOINT must be https://");
if ((env.API_CORS_ORIGINS || "").includes("*")) bad.push("API_CORS_ORIGINS must not contain *");
for (const k of ["API_STORE", "DEV_SIMULATE_SPEED", "DEV_SAMPLE_VIDEO", "JOBS_DB_PATH", "WORKER_NOTIFIER", "WORKER_DISPATCH", "QUEUE_MAX_AGE_SECONDS"]) if (env[k]) bad.push(`${k} is a development setting and must not be set in production`);
if (!env.VIDEO_RETENTION_DAYS || /<.*>/.test(env.VIDEO_RETENTION_DAYS)) warn.push("VIDEO_RETENTION_DAYS is not decided (owner decision); also set the same lifecycle rule on the bucket");
for (const k of ["TEMPLATE_REGISTRY_PATH", "CATALOG_PATH"]) need(k);
if (env.TRUST_PROXY !== "1") warn.push("TRUST_PROXY is not 1: the per-IP limit is not applied. Set it only behind a proxy that appends the real client address");
const pk = env.PARTNER_KEYS_PATH;
if (!pk) warn.push("PARTNER_KEYS_PATH is not set: partner keys will be refused (the API will have no public callers)");
else if (existsSync(pk)) {
  try {
    const d = JSON.parse(readFileSync(pk, "utf8")); const act = (d.keys || []).filter((k) => k.status === "active" && !(k.expires && Date.parse(k.expires) <= Date.now()));
    if (!act.length) warn.push("the partner key file has no active key");
    if (process.platform !== "win32" && (statSync(pk).mode & 0o077)) warn.push("the partner key file is readable by other users (chmod 600)");
  } catch { bad.push("the partner key file is not valid JSON"); }
} else warn.push("PARTNER_KEYS_PATH points to a file that is not on THIS machine (fine if it is mounted into the container)");
if (process.platform !== "win32" && (statSync(file).mode & 0o077)) warn.push("the env file is readable by other users (chmod 600)");
for (const w of warn) console.log("WARN  " + w);
for (const b of bad) console.log("FAIL  " + b);
console.log(bad.length ? `\n${bad.length} problem(s). Nothing was contacted.` : "\nOK: the environment file is consistent with the production rules. Nothing was contacted (this does not prove the database or bucket work: see the runbook smoke test).");
process.exit(bad.length ? 1 : 0);
