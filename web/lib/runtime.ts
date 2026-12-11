// Composition root: builds the dependencies from environment variables (names only in web/.env.example; values never in code or logs).
// FAIL CLOSED: in production every dependency must be real (PostgreSQL, S3 storage, JWT verification); the in-memory store and the local-folder storage exist only for development,
// tests and the no-GPU staging, and are refused when NODE_ENV=production. Tests build a Runtime directly with `createRuntime` and inject fakes.
import { createPartnerVerifier, type PartnerVerifier } from "./partner_keys";
import { createVerifier, type AuthConfig, type Verifier } from "./auth";
import { Catalog } from "./catalog";
import { isWorkerCode } from "./errors";
import { MemoryJobStore, type JobStore } from "./db";
import { PostgresJobStore } from "./db_pg";
import { dbSettingsFromEnv } from "./db_config";
import { SqliteJobStore } from "./db_sqlite";
import { S3Storage } from "./storage_s3";
import { LocalStorage, type Storage } from "./storage";
import { RateLimiter, limitsFromEnv } from "./ratelimit";
import { LocalHttpNotifier } from "./worker_http";
import { DispatchCoordinator } from "./worker_dispatch";
import { queueAgeFromEnv, startQueueAgeSweeper } from "./queue_age";
import { NoopNotifier, type WorkerNotifier } from "./worker_port";

export interface Runtime {
  store: JobStore;
  storage: Storage;
  verify: Verifier;
  catalog: Catalog;
  corsOrigins: string[];
  videoLinkTtlSeconds: number;
  queueAge?: { stop(): void };       // queue-age policy (lib/queue_age.ts): fails jobs that wait in `queued` too long; absent = off (the default) or a store that cannot do it (PostgreSQL)
  dispatcher?: DispatchCoordinator;  // real-worker dispatch (accept/reject, one dispatch per job, timeout + retries); absent = demo mode / database dispatch
  worker?: WorkerNotifier;           // told the id of every NEW job (best effort); default: nothing to do, the database dispatches (lib/worker_port.ts)
  videoRetentionSeconds?: number;   // a completed video's download link is refused (410) this long after the job finished; absent = no limit (tests)
  docsEnabled?: boolean;            // GET /v1/docs and /v1/openapi.yaml; API_DOCS=0 switches them off
  partners?: PartnerVerifier;   // partner API keys (public API); absent = partner keys are not accepted. Enabled only by PARTNER_KEYS_PATH.
  limiter?: RateLimiter;            // absent = no application-level rate limiting (tests that do not exercise it)
  trustProxy?: boolean;              // true only behind a proxy that appends the real client address to X-Forwarded-For
  consentWording?: string;           // id of the legal-approved consent wording the client showed (CONSENT_WORDING_VERSION). Set = the "I own / have permission" declaration is REQUIRED and stored with each job (public.photo_consent). Required in production.
  localStorage?: LocalStorage;       // set only when the local driver is in use (it serves /v1/media/<token>)
}

type Env = Record<string, string | undefined>;
/** DEV_SIMULATE_FAILURES="template_id=WORKER_CODE,..." makes the listed templates ALWAYS fail with that worker error in the no-GPU development simulation, so a frontend can build its failed-job
 * screens against the real local API. Development only (the in-memory store is refused in production). */
export function parseSimulatedFailures(raw: string | undefined): Record<string, string> {
  const out: Record<string, string> = {};
  for (const part of (raw || "").split(",").map((x) => x.trim()).filter(Boolean)) {
    const [id, code, ...rest] = part.split("=");
    if (rest.length || !/^[a-z0-9_]{1,40}$/.test(id ?? "") || !isWorkerCode(code)) throw new Error(`DEV_SIMULATE_FAILURES: bad entry "${part.slice(0, 60)}" (use template_id=WORKER_ERROR_CODE)`);
    out[id] = code;
  }
  return out;
}

/** VIDEO_RETENTION_DAYS: how long a finished video stays downloadable. OWNER DECISION still open (docs/STATUS.md): the default of 30 days is a placeholder. Range 1 to 3650 days. */
export function retentionSecondsFromEnv(raw: string | undefined): number {
  const days = raw === undefined || raw === "" ? 30 : Number(raw);
  if (!Number.isFinite(days) || days < 1 || days > 3650) throw new Error("VIDEO_RETENTION_DAYS must be a number from 1 to 3650");
  return Math.floor(days * 86400);
}

const await_close = (s: JobStore) => { void s.close().catch(() => undefined); };       // a bad setting must not leave an open database file behind
/** S3_REGION if set; otherwise the region named in a DigitalOcean Spaces endpoint (https://nyc3.digitaloceanspaces.com -> nyc3); otherwise "auto" (other S3-compatible stores). Spaces signs requests for its real region. */
export function s3RegionFromEnv(env: Env): string {
  if (env.S3_REGION) return env.S3_REGION;
  try { const m = /^([a-z0-9]+)\.digitaloceanspaces\.com$/.exec(new URL(env.S3_ENDPOINT ?? "").hostname); if (m) return m[1]; } catch { /* not a URL: S3Storage reports it */ }
  return "auto";
}
const need = (env: Env, name: string) => { const v = env[name]; if (!v) throw new Error(`configuration missing: ${name}`); return v; };

/** WORKER_NOTIFIER: "database-dispatch" (default, nothing to tell: the database dispatches) or "local-http" (a worker on THIS computer, WORKER_NOTIFY_URL, loopback only, development only). */
export function notifierFromEnv(env: Env, prod: boolean): WorkerNotifier {
  const kind = env.WORKER_NOTIFIER || "database-dispatch";
  if (kind === "database-dispatch") return new NoopNotifier();
  if (kind !== "local-http") throw new Error("WORKER_NOTIFIER must be database-dispatch or local-http");
  if (prod) throw new Error("WORKER_NOTIFIER=local-http is refused in production");
  return new LocalHttpNotifier(need(env, "WORKER_NOTIFY_URL"));
}

/** WORKER_DISPATCH: "off" (default: demo mode, or the database dispatches) or "on" (explicit real-worker mode: needs WORKER_NOTIFIER=local-http and a store that can fail a rejected job: SQLite).
 *  Tuning: DISPATCH_MAX_ATTEMPTS (1-10, default 3), DISPATCH_TIMEOUT_MS (50-30000, default 2000). Development only until a real remote adapter exists. */
export function dispatcherFromEnv(env: Env, prod: boolean, worker: WorkerNotifier, store: JobStore): DispatchCoordinator | undefined {
  const mode = env.WORKER_DISPATCH || "off";
  if (mode === "off") return undefined;
  if (mode !== "on") throw new Error("WORKER_DISPATCH must be off or on");
  if (prod) throw new Error("WORKER_DISPATCH=on is refused in production (no remote worker adapter exists yet)");
  if (!worker.dispatch) throw new Error("WORKER_DISPATCH=on needs a worker adapter that answers accept/reject: set WORKER_NOTIFIER=local-http");
  if (!store.failQueued) throw new Error("WORKER_DISPATCH=on needs API_STORE=sqlite or memory (the store must be able to fail a rejected job)");
  const num = (name: string, def: number, lo: number, hi: number) => { const raw = env[name]; if (raw === undefined || raw === "") return def; const v = Number(raw); if (!Number.isInteger(v) || v < lo || v > hi) throw new Error(`${name} must be a whole number from ${lo} to ${hi}`); return v; };
  return new DispatchCoordinator({ name: worker.name, dispatch: worker.dispatch.bind(worker) }, store, { maxAttempts: num("DISPATCH_MAX_ATTEMPTS", 3, 1, 10), attemptTimeoutMs: num("DISPATCH_TIMEOUT_MS", 2000, 50, 30000) });
}

export function runtimeFromEnv(env: Env = process.env): Runtime {
  const prod = env.NODE_ENV === "production";
  // --- auth (always required)
  const auth: AuthConfig = { issuer: need(env, "AUTH_ISSUER"), audience: env.AUTH_AUDIENCE || "authenticated", secret: env.AUTH_JWT_SECRET || undefined, jwksUrl: env.AUTH_JWKS_URL || undefined, allowAnonymous: env.AUTH_ALLOW_ANONYMOUS === "1" };
  // --- storage
  const driver = env.STORAGE_DRIVER || (prod ? "s3" : "local");
  let storage: Storage; let local: LocalStorage | undefined;
  if (driver === "s3") {
    storage = new S3Storage({ endpoint: need(env, "S3_ENDPOINT"), bucket: need(env, "S3_BUCKET"), accessKeyId: need(env, "S3_ACCESS_KEY_ID"), secretAccessKey: need(env, "S3_SECRET_ACCESS_KEY"), region: s3RegionFromEnv(env) });
  } else if (driver === "local") {
    if (prod) throw new Error("STORAGE_DRIVER=local is refused in production");
    local = new LocalStorage(need(env, "LOCAL_STORAGE_DIR"), need(env, "PUBLIC_BASE_URL"), need(env, "MEDIA_SIGNING_SECRET"));
    storage = local;
  } else throw new Error("STORAGE_DRIVER must be s3 or local");
  const worker = notifierFromEnv(env, prod);            // validated BEFORE any store is opened, so a bad setting cannot leave an open database file behind
  // --- job store
  let store: JobStore;
  const db = dbSettingsFromEnv(env, prod);              // validated before anything is opened; never connects, never falls back to another database (lib/db_config.ts)
  if (db.provider === "postgres") store = new PostgresJobStore(db.url!, db.pool);
  else if (db.provider === "memory") {
    const speed = Number(env.DEV_SIMULATE_SPEED || "1");
    const failures = parseSimulatedFailures(env.DEV_SIMULATE_FAILURES);
    store = new MemoryJobStore({ simulate: { speed: speed > 0 ? speed : 1, failure: (row) => failures[row.template_id] ?? null, onComplete: async (row) => {            // no-GPU staging: fake progress, one sample video for every job
      const key = `outputs/${row.id}.mp4`;
      const { readFileSync } = await import("node:fs");
      await storage.putBytes(key, readFileSync(need(env, "DEV_SAMPLE_VIDEO")));
      return key;
    } } });
  } else {                                                                          // sqlite (development: job state shared with a LOCAL worker through one SQLite file, lib/db_sqlite.ts)
    store = new SqliteJobStore(need(env, "JOBS_DB_PATH"));
  }
  let dispatcher: DispatchCoordinator | undefined;
  try { dispatcher = dispatcherFromEnv(env, prod, worker, store); } catch (e) { await_close(store); throw e; }
  let queueAge: { stop(): void } | undefined;
  try {
    const qa = queueAgeFromEnv(env, store);
    if (qa.warning) console.warn("queue_age_disabled", qa.warning);
    if (qa.config) queueAge = startQueueAgeSweeper(store, storage, qa.config);
  } catch (e) { await_close(store); throw e; }
  const cors = (env.API_CORS_ORIGINS || "").split(",").map((s) => s.trim()).filter(Boolean);
  if (prod && cors.includes("*")) throw new Error("API_CORS_ORIGINS must list exact origins in production, not *");
  const consentWording = env.CONSENT_WORDING_VERSION?.trim() || undefined;
  if (consentWording !== undefined && !/^[A-Za-z0-9._-]{1,32}$/.test(consentWording)) throw new Error("CONSENT_WORDING_VERSION must be 1-32 characters of A-Z a-z 0-9 . _ -");
  if (prod && !consentWording) { await_close(store); throw new Error("CONSENT_WORDING_VERSION is required in production (the id of the owner/legal-approved consent wording)"); }
  return {
    consentWording, store, storage, verify: createVerifier(auth), corsOrigins: cors, localStorage: local,
    partners: env.PARTNER_KEYS_PATH ? createPartnerVerifier(env.PARTNER_KEYS_PATH) : undefined,
    limiter: new RateLimiter(limitsFromEnv(env)), trustProxy: env.TRUST_PROXY === "1", docsEnabled: env.API_DOCS !== "0", worker, dispatcher, queueAge,
    videoRetentionSeconds: retentionSecondsFromEnv(env.VIDEO_RETENTION_DAYS),
    catalog: new Catalog(need(env, "TEMPLATE_REGISTRY_PATH"), need(env, "CATALOG_PATH"), { strict: prod || env.CATALOG_STRICT === "1", filesRoot: env.TEMPLATE_FILES_ROOT || undefined, selfPreviewBase: env.TEMPLATE_SELF_PREVIEW === "0" ? undefined : (env.PUBLIC_BASE_URL ?? "") }),
    videoLinkTtlSeconds: Math.min(3600, Math.max(30, Number(env.VIDEO_LINK_TTL_SECONDS || "600"))),
  };
}

let cached: Runtime | null = null;
let override: Runtime | null = null;
export function getRuntime(): Runtime { return override ?? (cached ??= runtimeFromEnv()); }
/** Tests only: replace the runtime; pass null to restore. */
export function setRuntimeForTests(rt: Runtime | null) { override = rt; }
