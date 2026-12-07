// PostgreSQL facts behind the queue-age limitation, against a REAL throwaway PostgreSQL 16 with the project's migrations (scripts/run_web_tests.py starts it; skipped without the DSNs). Nothing is changed
// in the database setup: this only PROVES that the API role cannot expire queued jobs and that the database's own function (worker role) can. Synthetic ids only.
import { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { PostgresJobStore } from "../../lib/db_pg";

const ADMIN = process.env.MYTREND_TEST_PG_ADMIN_DSN, API = process.env.MYTREND_TEST_PG_API_DSN, WORKER = process.env.MYTREND_TEST_PG_WORKER_DSN;
const d = ADMIN && API && WORKER ? describe : describe.skip;
const jid = (n: number) => n.toString(16).padStart(24, "0");

d("queue-age expiry on PostgreSQL (real database)", () => {
  let admin: Client; let store: PostgresJobStore;
  beforeAll(async () => { admin = new Client({ connectionString: ADMIN }); await admin.connect(); store = new PostgresJobStore(API!); });
  afterAll(async () => { await store.close(); await admin.end(); });
  beforeEach(async () => { await admin.query("TRUNCATE public.jobs, public.job_reports"); });
  const job = (n: number) => ({ id: jid(n), templateId: "solo_a", idemKey: `idem-${n}`, inputKey: `uploads/${jid(n)}.png`, inputKey2: null });
  async function asApi<T>(user: string, fn: (c: Client) => Promise<T>): Promise<T> {
    const c = new Client({ connectionString: API }); await c.connect();
    try { await c.query("BEGIN"); await c.query("SELECT set_config('app.user_id', $1, true)", [user]); const r = await fn(c); await c.query("ROLLBACK"); return r; } finally { await c.end(); }
  }

  it("the API role CANNOT fail a queued job (no UPDATE right) and CANNOT call the expiry function; the API store has no expireQueued", async () => {
    await store.create("u1", job(1));
    await expect(asApi("u1", (c) => c.query("UPDATE public.jobs SET state = 'failed', error_code = 'EXPIRED' WHERE state = 'queued'"))).rejects.toThrow(/permission denied/);
    await expect(asApi("u1", (c) => c.query("SELECT public.mytrend_expire_old(0)"))).rejects.toThrow(/permission denied/);
    expect(typeof (store as unknown as { expireQueued?: unknown }).expireQueued).toBe("undefined");
    expect((await store.getForUser(jid(1), "u1"))!.state).toBe("queued");                           // nothing changed
  });

  it("the database's OWN mechanism works for the worker role: public.mytrend_expire_old fails over-age queued AND processing jobs with EXPIRED and leaves finished jobs alone (the 24 h pg_cron schedule is NOT applied anywhere)", async () => {
    await store.create("u1", job(1)); await store.create("u2", job(2)); await store.create("u3", job(3));
    await admin.query("UPDATE public.jobs SET state = 'processing' WHERE id = $1", [jid(2)]);
    await admin.query("UPDATE public.jobs SET state = 'completed', progress = 100, finished_at = 1 WHERE id = $1", [jid(3)]);
    await new Promise((r) => setTimeout(r, 60));
    const w = new Client({ connectionString: WORKER }); await w.connect();
    try { expect(Number((await w.query("SELECT public.mytrend_expire_old(0.02) AS n")).rows[0].n)).toBe(2); } finally { await w.end(); }
    const rows = (await admin.query("SELECT id, state, error_code FROM public.jobs ORDER BY id")).rows;
    expect(rows).toEqual([{ id: jid(1), state: "failed", error_code: "EXPIRED" }, { id: jid(2), state: "failed", error_code: "EXPIRED" }, { id: jid(3), state: "completed", error_code: null }]);
  });
});
