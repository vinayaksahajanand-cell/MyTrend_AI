// QUEUE-AGE policy (development stores): a job that sits in `queued` for too long (the worker never claimed it: it was never dispatched, the notification was lost and no worker polls, the
// worker is down) is failed with EXPIRED instead of waiting forever, and its uploaded photos are deleted. Off unless QUEUE_MAX_AGE_SECONDS is set. The state change is the store's guarded atomic
// `expireQueued` (a processing or finished job is never touched). Photos: the API wrote them, so it removes them (idempotent deletes of the four possible keys; failures are ignored: the
// worker's janitor and the bucket lifecycle rule are the backstops). Logs carry job ids and counts only.
// PostgreSQL: NOT available. The API's database role has only SELECT and INSERT on jobs (infra/sql/007_api.sql; 009 adds a guarded DELETE), so it cannot fail a job. Expiry there is done by the database
// itself: public.mytrend_expire_old(max_age) (infra/sql/001_jobs.sql, executable by the worker role only) scheduled by pg_cron (infra/sql/002, 86400 s = 24 h, NOT applied anywhere yet). Granting the API role
// anything new is a production database permission change and was deliberately NOT done: with PostgreSQL the policy stays disabled and a warning says so.
import type { JobStore } from "./db";
import type { Storage } from "./storage";

export interface QueueAgeConfig { maxAgeSeconds: number; intervalSeconds: number }
export type QueueAgeLog = (event: string, fields: Record<string, string | number | boolean>) => void;
const defaultLog: QueueAgeLog = (e, f) => console.log(e, JSON.stringify(f));

/** The four keys the API may have written for a job (one photo or two, JPEG or PNG). */
export const photoKeys = (jobId: string) => ["jpg", "png"].flatMap((ext) => [`uploads/${jobId}.${ext}`, `uploads/${jobId}_2.${ext}`]);

/** QUEUE_MAX_AGE_SECONDS (60 to 604800; unset or empty = policy off) and QUEUE_SWEEP_SECONDS (5 to 3600, default 60). Refused in production with a clear error only when the value is invalid; with a store that cannot
 *  expire jobs (PostgreSQL) it returns undefined and `warning` says why (the caller logs it). */
export function queueAgeFromEnv(env: Record<string, string | undefined>, store: JobStore | Pick<JobStore, "expireQueued">): { config?: QueueAgeConfig; warning?: string } {
  const raw = env.QUEUE_MAX_AGE_SECONDS;
  if (raw === undefined || raw === "") return {};
  const num = (name: string, v: string, lo: number, hi: number) => { const n = Number(v); if (!Number.isInteger(n) || n < lo || n > hi) throw new Error(`${name} must be a whole number from ${lo} to ${hi}`); return n; };
  const maxAgeSeconds = num("QUEUE_MAX_AGE_SECONDS", raw, 60, 604800);
  const intervalSeconds = env.QUEUE_SWEEP_SECONDS ? num("QUEUE_SWEEP_SECONDS", env.QUEUE_SWEEP_SECONDS, 5, 3600) : 60;
  if (!store.expireQueued) return { warning: "QUEUE_MAX_AGE_SECONDS is ignored: this job store cannot expire queued jobs (the PostgreSQL API role has no UPDATE right; use the database function mytrend_expire_old, see docs/REAL_WORKER_DISPATCH.md)" };
  return { config: { maxAgeSeconds, intervalSeconds } };
}

/** One sweep: fail the over-age queued jobs (guarded, atomic), then delete their photos. Never throws. */
export async function sweepQueueAge(store: Pick<JobStore, "expireQueued">, storage: Pick<Storage, "delete">, maxAgeSeconds: number, log: QueueAgeLog = defaultLog): Promise<string[]> {
  let ids: string[] = [];
  try { ids = (await store.expireQueued?.(maxAgeSeconds, "EXPIRED")) ?? []; } catch { log("queue_age_sweep_failed", { stage: "state" }); return []; }
  for (const id of ids) {
    let photosFailed = 0;
    for (const k of photoKeys(id)) { try { await storage.delete(k); } catch { photosFailed++; } }
    log("queue_age_expired", { job: id, photo_delete_failures: photosFailed });
  }
  return ids;
}

/** Runs the sweep every `intervalSeconds` (the timer never keeps the process alive). Only ONE sweeper per process: a hot reload of the development server replaces the previous one. */
export function startQueueAgeSweeper(store: Pick<JobStore, "expireQueued">, storage: Pick<Storage, "delete">, cfg: QueueAgeConfig, log: QueueAgeLog = defaultLog): { stop(): void } {
  const g = globalThis as unknown as Record<symbol, { stop(): void } | undefined>;
  const KEY = Symbol.for("mytrend.queueAgeSweeper");
  g[KEY]?.stop();
  let running = false;
  const timer = setInterval(() => { if (running) return; running = true; void sweepQueueAge(store, storage, cfg.maxAgeSeconds, log).finally(() => { running = false; }); }, cfg.intervalSeconds * 1000);
  timer.unref?.();
  const handle = { stop: () => { clearInterval(timer); if (g[KEY] === handle) g[KEY] = undefined; } };
  g[KEY] = handle;
  log("queue_age_sweeper_started", { max_age_s: cfg.maxAgeSeconds, every_s: cfg.intervalSeconds });
  return handle;
}
