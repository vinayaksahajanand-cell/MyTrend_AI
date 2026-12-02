// Composition root: builds the dependencies from environment variables (names only in web/.env.example; values never in code or logs).
// FAIL CLOSED: in production every dependency must be real (PostgreSQL, S3 storage, JWT verification); the in-memory store and the local-folder storage exist only for development,
// tests and the no-GPU staging, and are refused when NODE_ENV=production. Tests build a Runtime directly with `createRuntime` and inject fakes.
import { createVerifier, type AuthConfig, type Verifier } from "./auth";
import { Catalog } from "./catalog";
import { isWorkerCode } from "./errors";
import { MemoryJobStore, type JobStore } from "./db";
import { PostgresJobStore } from "./db_pg";
import { S3Storage } from "./storage_s3";
import { LocalStorage, type Storage } from "./storage";
import { RateLimiter, limitsFromEnv } from "./ratelimit";
import { NoopNotifier, type WorkerNotifier } from "./worker_port";

export interface Runtime {
  store: JobStore;
  storage: Storage;
  verify: Verifier;
  catalog: Catalog;
  corsOrigins: string[];
  videoLinkTtlSeconds: number;
  worker?: WorkerNotifier;           // told the id of every NEW job (best effort); default: nothing to do, the database dispatches (lib/worker_port.ts)
  videoRetentionSeconds?: number;   // a completed video's download link is refused (410) this long after the job finished; absent = no limit (tests)
  docsEnabled?: boolean;            // GET /v1/docs and /v1/openapi.yaml; API_DOCS=0 switches them off
  limiter?: RateLimiter;            // absent = no application-level rate limiting (tests that do not exercise it)
  trustProxy?: boolean;              // true only behind a proxy that appends the real client address to X-Forwarded-For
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

const need = (env: Env, name: string) => { const v = env[name]; if (!v) throw new Error(`configuration missing: ${name}`); return v; };

export function runtimeFromEnv(env: Env = process.env): Runtime {
  const prod = env.NODE_ENV === "production";
  // --- auth (always required)
  const auth: AuthConfig = { issuer: need(env, "AUTH_ISSUER"), audience: env.AUTH_AUDIENCE || "authenticated", secret: env.AUTH_JWT_SECRET || undefined, jwksUrl: env.AUTH_JWKS_URL || undefined, allowAnonymous: env.AUTH_ALLOW_ANONYMOUS === "1" };
  // --- storage
  const driver = env.STORAGE_DRIVER || (prod ? "s3" : "local");
  let storage: Storage; let local: LocalStorage | undefined;
  if (driver === "s3") {
    storage = new S3Storage({ endpoint: need(env, "S3_ENDPOINT"), bucket: need(env, "S3_BUCKET"), accessKeyId: need(env, "S3_ACCESS_KEY_ID"), secretAccessKey: need(env, "S3_SECRET_ACCESS_KEY"), region: env.S3_REGION || "auto" });
  } else if (driver === "local") {
    if (prod) throw new Error("STORAGE_DRIVER=local is refused in production");
    local = new LocalStorage(need(env, "LOCAL_STORAGE_DIR"), need(env, "PUBLIC_BASE_URL"), need(env, "MEDIA_SIGNING_SECRET"));
    storage = local;
  } else throw new Error("STORAGE_DRIVER must be s3 or local");
  // --- job store
  let store: JobStore;
  if (env.DATABASE_URL_API) store = new PostgresJobStore(env.DATABASE_URL_API);
  else if (!prod && env.API_STORE === "memory") {
    const speed = Number(env.DEV_SIMULATE_SPEED || "1");
    const failures = parseSimulatedFailures(env.DEV_SIMULATE_FAILURES);
    store = new MemoryJobStore({ simulate: { speed: speed > 0 ? speed : 1, failure: (row) => failures[row.template_id] ?? null, onComplete: async (row) => {            // no-GPU staging: fake progress, one sample video for every job
      const key = `outputs/${row.id}.mp4`;
      const { readFileSync } = await import("node:fs");
      await storage.putBytes(key, readFileSync(need(env, "DEV_SAMPLE_VIDEO")));
      return key;
    } } });
  } else throw new Error("configuration missing: DATABASE_URL_API (the in-memory store needs API_STORE=memory and is refused in production)");
  const cors = (env.API_CORS_ORIGINS || "").split(",").map((s) => s.trim()).filter(Boolean);
  if (prod && cors.includes("*")) throw new Error("API_CORS_ORIGINS must list exact origins in production, not *");
  return {
    store, storage, verify: createVerifier(auth), corsOrigins: cors, localStorage: local,
    limiter: new RateLimiter(limitsFromEnv(env)), trustProxy: env.TRUST_PROXY === "1", docsEnabled: env.API_DOCS !== "0", worker: new NoopNotifier(),
    videoRetentionSeconds: retentionSecondsFromEnv(env.VIDEO_RETENTION_DAYS),
    catalog: new Catalog(need(env, "TEMPLATE_REGISTRY_PATH"), need(env, "CATALOG_PATH"), { strict: prod || env.CATALOG_STRICT === "1", filesRoot: env.TEMPLATE_FILES_ROOT || undefined }),
    videoLinkTtlSeconds: Math.min(3600, Math.max(30, Number(env.VIDEO_LINK_TTL_SECONDS || "600"))),
  };
}

let cached: Runtime | null = null;
let override: Runtime | null = null;
export function getRuntime(): Runtime { return override ?? (cached ??= runtimeFromEnv()); }
/** Tests only: replace the runtime; pass null to restore. */
export function setRuntimeForTests(rt: Runtime | null) { override = rt; }
