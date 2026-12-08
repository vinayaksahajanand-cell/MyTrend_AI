// DEVELOPMENT-ONLY job store on a SQLite file that the Python worker (worker/jobs.py JobStore, STORE_BACKEND=sqlite) opens too. It lets the localhost API and a local worker share job state
// WITHOUT PostgreSQL, Docker or any account: the API inserts queued rows, the worker claims/renders/completes them, the API reads the row. Refused in production (see runtime.ts).
// The `jobs` table is IDENTICAL to worker/jobs.py SCHEMA (either side may create it first); create/get/list semantics are those of MemoryJobStore / PostgresJobStore
// (idempotent per live key, per-user active cap). The file runs in WAL mode with a busy timeout so the two processes can use it at the same time.
// Uses Node's built-in `node:sqlite` through process.getBuiltinModule, so no dependency is added and the bundler never sees it.
import { ApiError } from "./errors";
import { decodeCursor, encodeCursor, type JobStore, type NewJob, type Page } from "./db";
import { LIMITS } from "./validation";
import type { JobRow } from "./jobs";

// minimal structural types for node:sqlite (kept local so the code compiles on any @types/node)
interface Stmt { get(...p: unknown[]): Record<string, unknown> | undefined; all(...p: unknown[]): Record<string, unknown>[]; run(...p: unknown[]): unknown }
interface Db { exec(sql: string): void; prepare(sql: string): Stmt; close(): void }

export const WORKER_SCHEMA = `
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  template_id TEXT NOT NULL,
  idem_key TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('queued','processing','completed','failed')),
  progress INTEGER NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0,
  input_key TEXT,
  input_key_2 TEXT,
  output_key TEXT,
  error_code TEXT,
  internal_detail TEXT,
  worker_id TEXT,
  lease_until REAL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  started_at REAL,
  finished_at REAL,
  input_deleted INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_idem_live ON jobs (idem_key) WHERE state IN ('queued','processing','completed');
CREATE INDEX IF NOT EXISTS ix_jobs_state_created ON jobs (state, created_at);
CREATE INDEX IF NOT EXISTS ix_jobs_user_state ON jobs (user_id, state);
CREATE TABLE IF NOT EXISTS job_reports (
  job_id TEXT NOT NULL, user_id TEXT NOT NULL, template_id TEXT NOT NULL, reason TEXT NOT NULL, created_at REAL NOT NULL,
  PRIMARY KEY (job_id, user_id)
);`;

/** The user's per-photo declarations (the same record as PostgreSQL's public.photo_consent, migration 015) for the local no-account chain: the worker re-hashes each photo and
 *  requires a matching row before any render. Written in the SAME transaction as the job; a "no" never gets here (the service refuses the job first). */
export const CONSENT_SCHEMA = `
CREATE TABLE IF NOT EXISTS photo_consent (
  job_id TEXT NOT NULL, slot INTEGER NOT NULL CHECK (slot IN (1,2)), user_id TEXT NOT NULL, photo_sha256 TEXT NOT NULL,
  adult_confirmed INTEGER NOT NULL CHECK (adult_confirmed = 1), rights_confirmed INTEGER NOT NULL CHECK (rights_confirmed = 1),
  wording_version TEXT NOT NULL, attested_at REAL NOT NULL,
  PRIMARY KEY (job_id, slot)
);`;

const COLS = "id, user_id, template_id, state, progress, error_code, output_key, created_at, finished_at";

function openDb(path: string): Db {
  const mod = (process as unknown as { getBuiltinModule?: (id: string) => unknown }).getBuiltinModule?.("node:sqlite") as { DatabaseSync: new (p: string) => Db } | undefined;
  if (!mod) throw new Error("node:sqlite is not available in this Node version (Node 22.5 or newer is needed for API_STORE=sqlite)");
  return new mod.DatabaseSync(path);
}

export class SqliteJobStore implements JobStore {
  private readonly db: Db;
  constructor(path: string, private readonly now: () => number = () => Date.now() / 1000) {
    this.db = openDb(path);
    this.db.exec("PRAGMA busy_timeout = 30000");
    this.db.exec("PRAGMA journal_mode = WAL");
    this.db.exec(WORKER_SCHEMA);
    const cols = this.db.prepare("PRAGMA table_info(jobs)").all().map((r) => r.name);
    if (!cols.includes("input_key_2")) this.db.exec("ALTER TABLE jobs ADD COLUMN input_key_2 TEXT");        // a file made before two-person templates
    this.db.exec(CONSENT_SCHEMA);
  }

  private txn<T>(fn: () => T): T {
    this.db.exec("BEGIN IMMEDIATE");
    try { const out = fn(); this.db.exec("COMMIT"); return out; }
    catch (e) { try { this.db.exec("ROLLBACK"); } catch { /* already rolled back */ } throw e; }
  }

  async create(userId: string, j: NewJob) {
    return this.txn(() => {
      const live = this.db.prepare("SELECT id FROM jobs WHERE idem_key = ? AND user_id = ? AND state IN ('queued','processing','completed')").get(j.idemKey, userId);
      if (live) return { jobId: live.id as string, created: false };
      const n = this.db.prepare("SELECT COUNT(*) AS c FROM jobs WHERE user_id = ? AND state IN ('queued','processing')").get(userId)!.c as number;
      if (n >= LIMITS.maxActivePerUser) throw new ApiError("TOO_MANY_JOBS", `user has ${n} active jobs`);
      const t = this.now();
      this.db.prepare("INSERT INTO jobs (id,user_id,template_id,idem_key,state,progress,attempts,input_key,input_key_2,created_at,updated_at) VALUES (?,?,?,?,'queued',0,0,?,?,?,?)")
        .run(j.id, userId, j.templateId, j.idemKey, j.inputKey, j.inputKey2, t, t);
      for (const k of j.consent ?? []) {                                            // the declarations in the SAME transaction: no job without its records, no record without its job
        this.db.prepare("INSERT INTO photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) VALUES (?,?,?,?,1,1,?,?)")
          .run(j.id, k.slot, userId, k.photoSha256, k.wordingVersion, t);
      }
      return { jobId: j.id, created: true };
    });
  }

  async getForUser(jobId: string, userId: string): Promise<JobRow | null> {
    return (this.db.prepare(`SELECT ${COLS} FROM jobs WHERE id = ? AND user_id = ?`).get(jobId, userId) as unknown as JobRow | undefined) ?? null;
  }

  async listForUser(userId: string, limit: number, cursor: string | null): Promise<Page> {
    const [t, id] = cursor ? decodeCursor(cursor) : [null, null];
    const rows = (t === null
      ? this.db.prepare(`SELECT ${COLS} FROM jobs WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?`).all(userId, limit + 1)
      : this.db.prepare(`SELECT ${COLS} FROM jobs WHERE user_id = ? AND (created_at < ? OR (created_at = ? AND id < ?)) ORDER BY created_at DESC, id DESC LIMIT ?`).all(userId, t, t, id, limit + 1)) as unknown as JobRow[];
    const page = rows.slice(0, limit);
    return { rows: page, nextCursor: rows.length > limit ? encodeCursor(page[page.length - 1].created_at, page[page.length - 1].id) : null };
  }

  async createReport(userId: string, jobId: string, templateId: string, reason: string): Promise<boolean> {
    if (!this.db.prepare("SELECT 1 AS x FROM jobs WHERE id = ? AND user_id = ?").get(jobId, userId)) return false;
    this.db.prepare("INSERT OR IGNORE INTO job_reports (job_id, user_id, template_id, reason, created_at) VALUES (?,?,?,?,?)").run(jobId, userId, templateId, reason, this.now());
    return true;
  }

  async deleteForUser(jobId: string, userId: string): Promise<boolean> {
    const r = this.db.prepare("DELETE FROM jobs WHERE id = ? AND user_id = ? AND state IN ('completed','failed')").run(jobId, userId) as { changes?: number | bigint };
    return Number(r.changes ?? 0) > 0;
  }

  async failQueued(jobId: string, errorCode: string): Promise<boolean> {
    const t = this.now();
    const r = this.db.prepare("UPDATE jobs SET state='failed', error_code=?, finished_at=?, updated_at=? WHERE id=? AND state='queued'").run(errorCode, t, t, jobId) as { changes?: number | bigint };
    return Number(r.changes ?? 0) > 0;                                           // one atomic statement: it cannot overwrite a job the worker claimed a moment earlier
  }

  async expireQueued(olderThanSeconds: number, errorCode: string): Promise<string[]> {
    const t = this.now();
    // ONE statement: the WHERE clause is the guard (still queued AND untouched for longer than the limit). The worker claims with its own guarded UPDATE, so whichever runs first wins and the other matches no row.
    const rows = this.db.prepare("UPDATE jobs SET state='failed', error_code=?, finished_at=?, updated_at=? WHERE state='queued' AND updated_at < ? RETURNING id").all(errorCode, t, t, t - olderThanSeconds);
    return rows.map((r) => r.id as string);
  }

  async ping() { try { return this.db.prepare("SELECT 1 AS ok").get()!.ok === 1; } catch { return false; } }
  private closed = false;
  async close() { if (!this.closed) { this.closed = true; this.db.close(); } }        // safe to call twice
}
