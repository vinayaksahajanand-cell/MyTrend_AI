// Job deletion against a REAL throwaway PostgreSQL 16 with migrations 007 + 009 and the least-privilege role mytrend_api (scripts/run_web_tests.py starts it). Skipped without the DSNs.
// Proves what the DATABASE enforces regardless of the application code: only the bound user's FINISHED jobs can be deleted.
import { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { PostgresJobStore } from "../../lib/db_pg";

const ADMIN = process.env.MYTREND_TEST_PG_ADMIN_DSN, API = process.env.MYTREND_TEST_PG_API_DSN;
const d = ADMIN && API ? describe : describe.skip;
const jid = (n: number) => n.toString(16).padStart(24, "0");

d("job deletion (real database, row-level security)", () => {
  let admin: Client; let store: PostgresJobStore;
  beforeAll(async () => { admin = new Client({ connectionString: ADMIN }); await admin.connect(); store = new PostgresJobStore(API!); });
  afterAll(async () => { await store.close(); await admin.end(); });
  beforeEach(async () => { await admin.query("TRUNCATE public.jobs, public.job_reports"); });
  const job = (n: number) => ({ id: jid(n), templateId: "solo_a", idemKey: `idem-${n}`, inputKey: `uploads/${jid(n)}.png`, inputKey2: null });
  const state = (n: number, s: string) => admin.query("UPDATE public.jobs SET state = $2 WHERE id = $1", [jid(n), s]);
  const ids = async () => (await admin.query("SELECT id FROM public.jobs ORDER BY id")).rows.map((r) => r.id);
  async function asApi<T>(user: string, fn: (c: Client) => Promise<T>): Promise<T> {
    const c = new Client({ connectionString: API }); await c.connect();
    try { await c.query("BEGIN"); await c.query("SELECT set_config('app.user_id', $1, true)", [user]); const r = await fn(c); await c.query("ROLLBACK"); return r; } finally { await c.end(); }
  }

  it("deletes the user's own completed or failed job; true once, false afterwards", async () => {
    await store.create("u1", job(1)); await store.create("u1", job(2)); await state(1, "completed"); await state(2, "failed");
    expect(await store.deleteForUser(jid(1), "u1")).toBe(true);
    expect(await store.deleteForUser(jid(1), "u1")).toBe(false);
    expect(await store.deleteForUser(jid(2), "u1")).toBe(true);
    expect(await ids()).toEqual([]);
  });

  it("never deletes an active job or another user's job (store level)", async () => {
    await store.create("u1", job(1)); await store.create("u1", job(2)); await store.create("u2", job(3));
    await state(2, "processing"); await state(3, "completed");
    expect(await store.deleteForUser(jid(1), "u1")).toBe(false);          // queued
    expect(await store.deleteForUser(jid(2), "u1")).toBe(false);          // processing
    expect(await store.deleteForUser(jid(3), "u1")).toBe(false);          // u2's
    expect(await ids()).toEqual([jid(1), jid(2), jid(3)]);
  });

  it("the DATABASE refuses what the application would never do: a blanket DELETE only touches the bound user's finished rows; no user bound deletes nothing; UPDATE stays forbidden", async () => {
    await store.create("u1", job(1)); await store.create("u1", job(2)); await store.create("u2", job(3)); await store.create("u2", job(4));
    await state(1, "completed"); await state(2, "queued"); await state(3, "completed"); await state(4, "failed");
    expect(await asApi("u1", async (c) => (await c.query("DELETE FROM public.jobs")).rowCount)).toBe(1);            // only u1's completed row, not u1's queued row, not u2's rows
    expect(await asApi("nobody", async (c) => (await c.query("DELETE FROM public.jobs")).rowCount)).toBe(0);
    const unbound = new Client({ connectionString: API }); await unbound.connect();
    try { expect((await unbound.query("DELETE FROM public.jobs")).rowCount).toBe(0); } finally { await unbound.end(); }      // fail closed with no user bound
    await expect(asApi("u1", (c) => c.query("UPDATE public.jobs SET state = 'completed'"))).rejects.toThrow(/permission denied/);
    expect(await ids()).toEqual([jid(1), jid(2), jid(3), jid(4)]);                                                  // (the sessions above rolled back)
  });

  it("keeps the reports of a deleted job (moderation records)", async () => {
    await store.create("u1", job(1)); await state(1, "completed");
    expect(await store.createReport("u1", jid(1), "solo_a", "x")).toBe(true);
    expect(await store.deleteForUser(jid(1), "u1")).toBe(true);
    expect((await admin.query("SELECT count(*)::int AS c FROM public.job_reports")).rows[0].c).toBe(1);
  });
});
