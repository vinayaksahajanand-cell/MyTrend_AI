// PostgreSQL job store (Supabase Postgres in production). Connects as the LEAST-PRIVILEGE role `mytrend_api` (infra/sql/007_api.sql): it can INSERT queued jobs and SELECT a few columns,
// and ONLY rows of the user bound to the transaction (row-level security on `app.user_id`). It cannot update, delete, or read internal columns. Every query ALSO filters by user_id,
// so a forgotten WHERE clause would still not leak another user's job. The create logic is the same as worker/store_pg.py (advisory lock per user, live idempotency key, active cap).
import { Pool, type PoolClient, type PoolConfig } from "pg";
import { ApiError } from "./errors";
import { decodeCursor, encodeCursor, type JobStore, type NewJob, type Page } from "./db";
import { LIMITS } from "./validation";
import type { PoolSettings } from "./db_config";
import type { JobRow } from "./jobs";

const COLS = "id, user_id, template_id, state, progress, error_code, output_key, created_at, finished_at";
const LIVE = "('queued','processing','completed')";

export class PostgresJobStore implements JobStore {
  private readonly pool: Pool;
  constructor(cfg: string | PoolConfig, pool?: PoolSettings) {
    const s: PoolSettings = pool ?? { max: 5, connectionTimeoutMillis: 5000, idleTimeoutMillis: 30000 };       // the defaults when no DB_POOL_* / DB_*_TIMEOUT_MS setting is given
    this.pool = new Pool(typeof cfg === "string"
      ? { connectionString: cfg, max: s.max, connectionTimeoutMillis: s.connectionTimeoutMillis, idleTimeoutMillis: s.idleTimeoutMillis, ...(s.statementTimeoutMillis ? { statement_timeout: s.statementTimeoutMillis } : {}) }
      : cfg);
    this.pool.on("error", () => { /* an idle client error must not crash the process; the next query reconnects */ });
  }

  /** Runs fn in a transaction bound to the user: set_config(..., true) lasts for this transaction only, so it cannot leak to the next pooled use. */
  private async asUser<T>(userId: string, fn: (c: PoolClient) => Promise<T>): Promise<T> {
    let c: PoolClient;
    try { c = await this.pool.connect(); } catch { throw new ApiError("SERVICE_UNAVAILABLE", "database unreachable"); }
    try {
      await c.query("BEGIN");
      await c.query("SELECT set_config('app.user_id', $1, true)", [userId]);
      const out = await fn(c);
      await c.query("COMMIT");
      return out;
    } catch (e) {
      try { await c.query("ROLLBACK"); } catch { /* connection already gone */ }
      if (e instanceof ApiError) throw e;
      throw new ApiError("SERVICE_UNAVAILABLE", `database error ${(e as { code?: string }).code ?? "?"}`);       // never the message: it may contain data
    } finally {
      c.release();
    }
  }

  async create(userId: string, j: NewJob) {
    return this.asUser(userId, async (c) => {
      await c.query("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", [userId]);          // serialises this user's submissions: the cap check cannot race
      const live = await c.query(`SELECT id FROM public.jobs WHERE idem_key = $1 AND user_id = $2 AND state IN ${LIVE}`, [j.idemKey, userId]);
      if (live.rows[0]) return { jobId: live.rows[0].id as string, created: false };
      const n = await c.query("SELECT count(*)::int AS c FROM public.jobs WHERE user_id = $1 AND state IN ('queued','processing')", [userId]);
      if (n.rows[0].c >= LIMITS.maxActivePerUser) throw new ApiError("TOO_MANY_JOBS", `user has ${n.rows[0].c} active jobs`);
      const now = (await c.query("SELECT public.mytrend_now() AS n")).rows[0].n as number;
      const ins = await c.query(
        "INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, progress, attempts, input_key, input_key_2, created_at, updated_at) " +
        `VALUES ($1, $2, $3, $4, 'queued', 0, 0, $5, $6, $7, $7) ON CONFLICT (idem_key) WHERE state IN ${LIVE} DO NOTHING RETURNING id`,
        [j.id, userId, j.templateId, j.idemKey, j.inputKey, j.inputKey2, now]);
      if (!ins.rows[0]) throw new ApiError("INTERNAL", "idempotency conflict with a row that is not visible to this user");
      for (const k of j.consent ?? []) {                                            // the user's declarations, in the SAME transaction: no job without its records, no record without its job
        await c.query("INSERT INTO public.photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) VALUES ($1, $2, $3, $4, true, true, $5, $6)",
                      [j.id, k.slot, userId, k.photoSha256, k.wordingVersion, now]);
      }     // unreachable in practice (the key contains the user id)
      return { jobId: j.id, created: true };
    });
  }

  async getForUser(jobId: string, userId: string): Promise<JobRow | null> {
    return this.asUser(userId, async (c) => (await c.query(`SELECT ${COLS} FROM public.jobs WHERE id = $1 AND user_id = $2`, [jobId, userId])).rows[0] ?? null);
  }

  async listForUser(userId: string, limit: number, cursor: string | null): Promise<Page> {
    const [t, id] = cursor ? decodeCursor(cursor) : [null, null];
    return this.asUser(userId, async (c) => {
      const res = await c.query(
        `SELECT ${COLS} FROM public.jobs WHERE user_id = $1 AND ($2::float8 IS NULL OR (created_at, id) < ($2::float8, $3::text)) ORDER BY created_at DESC, id DESC LIMIT $4`,
        [userId, t, id, limit + 1]);
      const rows = res.rows as JobRow[];
      const page = rows.slice(0, limit);
      return { rows: page, nextCursor: rows.length > limit ? encodeCursor(page[page.length - 1].created_at, page[page.length - 1].id) : null };
    });
  }

  async createReport(userId: string, jobId: string, templateId: string, reason: string): Promise<boolean> {
    return this.asUser(userId, async (c) => {
      const mine = await c.query("SELECT 1 FROM public.jobs WHERE id = $1 AND user_id = $2", [jobId, userId]);
      if (!mine.rows[0]) return false;
      const now = (await c.query("SELECT public.mytrend_now() AS n")).rows[0].n as number;
      // The database ALSO refuses a report about another user's job (row-level security policy); ON CONFLICT: a second report of the same job by the same user is a no-op.
      await c.query("INSERT INTO public.job_reports (job_id, user_id, template_id, reason, created_at) VALUES ($1, $2, $3, $4, $5) ON CONFLICT (job_id, user_id) DO NOTHING", [jobId, userId, templateId, reason, now]);
      return true;
    });
  }

  /** Needs infra/sql/009_delete.sql: the API role may delete ONLY a finished job of the user bound to the transaction (row-level security), nothing else. */
  async deleteForUser(jobId: string, userId: string): Promise<boolean> {
    return this.asUser(userId, async (c) => ((await c.query("DELETE FROM public.jobs WHERE id = $1 AND user_id = $2 AND state IN ('completed','failed')", [jobId, userId])).rowCount ?? 0) > 0);
  }

  async ping(): Promise<boolean> {
    try { return (await this.pool.query("SELECT 1 AS ok")).rows[0].ok === 1; } catch { return false; }
  }
  async close() { await this.pool.end(); }
}
