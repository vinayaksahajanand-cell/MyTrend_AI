// Reports against a REAL throwaway PostgreSQL 16 with migration 008 and the least-privilege role mytrend_api (scripts/run_web_tests.py starts it). Skipped without the DSNs.
import { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { PostgresJobStore } from "../../lib/db_pg";

const ADMIN = process.env.MYTREND_TEST_PG_ADMIN_DSN, API = process.env.MYTREND_TEST_PG_API_DSN;
const d = ADMIN && API ? describe : describe.skip;
const jid = (n: number) => n.toString(16).padStart(24, "0");

d("job reports (real database, row-level security)", () => {
  let admin: Client; let store: PostgresJobStore;
  beforeAll(async () => { admin = new Client({ connectionString: ADMIN }); await admin.connect(); store = new PostgresJobStore(API!); });
  afterAll(async () => { await store.close(); await admin.end(); });
  beforeEach(async () => { await admin.query("TRUNCATE public.jobs, public.job_reports"); });
  const job = (n: number) => ({ id: jid(n), templateId: "solo_a", idemKey: `idem-${n}`, inputKey: `uploads/${jid(n)}.png`, inputKey2: null });
  const reports = async () => (await admin.query("SELECT job_id, user_id, template_id, reason, status, created_at FROM public.job_reports ORDER BY id")).rows;
  /** A raw session as the API role bound to `user`, to prove what the DATABASE refuses regardless of the application code. */
  async function asApi<T>(user: string, fn: (c: Client) => Promise<T>): Promise<T> {
    const c = new Client({ connectionString: API }); await c.connect();
    try { await c.query("BEGIN"); await c.query("SELECT set_config('app.user_id', $1, true)", [user]); const r = await fn(c); await c.query("ROLLBACK"); return r; } finally { await c.end(); }
  }

  it("stores a report for the user's own job with the template, status open and a database timestamp; a repeat is a no-op", async () => {
    await store.create("u1", job(1));
    expect(await store.createReport("u1", jid(1), "solo_a", "not consented")).toBe(true);
    expect(await store.createReport("u1", jid(1), "solo_a", "second try")).toBe(true);
    const rows = await reports();
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ job_id: jid(1), user_id: "u1", template_id: "solo_a", reason: "not consented", status: "open" });
    expect(rows[0].created_at).toBeGreaterThan(1.7e9);
  });
  it("refuses a report about another user's job or an unknown job (false) and stores nothing", async () => {
    await store.create("u1", job(1));
    expect(await store.createReport("u2", jid(1), "solo_a", "x")).toBe(false);
    expect(await store.createReport("u1", jid(9), "solo_a", "x")).toBe(false);
    expect(await reports()).toHaveLength(0);
  });
  it("the DATABASE refuses what the application would never do: a report for another user's job, a forged user_id, a status other than open, an update, a delete", async () => {
    await store.create("u1", job(1)); await store.create("u2", job(2));
    const ins = (c: Client, job_id: string, user: string, status = "open") => c.query("INSERT INTO public.job_reports (job_id, user_id, template_id, reason, created_at) VALUES ($1, $2, 'solo_a', 'x', 1)", [job_id, user]).then(() => status);
    await expect(asApi("u1", (c) => ins(c, jid(2), "u1"))).rejects.toThrow(/row-level security/);          // u2's job
    await expect(asApi("u1", (c) => ins(c, jid(1), "u2"))).rejects.toThrow(/row-level security/);          // forged user_id
    await expect(asApi("u1", (c) => ins(c, jid(9), "u1"))).rejects.toThrow(/row-level security/);          // job does not exist
    await expect(asApi("u1", (c) => c.query("INSERT INTO public.job_reports (job_id, user_id, template_id, reason, status, created_at) VALUES ($1, 'u1', 'solo_a', 'x', 'actioned', 1)", [jid(1)]))).rejects.toThrow(/permission denied/);   // status column not grantable
    await expect(asApi("", (c) => ins(c, jid(1), "u1"))).rejects.toThrow(/row-level security/);             // no user bound: fail closed
    await expect(asApi("u1", async (c) => { await ins(c, jid(1), "u1"); await c.query("UPDATE public.job_reports SET reason = 'changed'"); })).rejects.toThrow(/permission denied/);
    await expect(asApi("u1", async (c) => { await ins(c, jid(1), "u1"); await c.query("DELETE FROM public.job_reports"); })).rejects.toThrow(/permission denied/);
    expect(await reports()).toHaveLength(0);
  });
  it("the database refuses empty and over-long reasons, and the API role cannot read the reason text or another user's reports", async () => {
    await store.create("u1", job(1)); await store.create("u2", job(2));
    await store.createReport("u1", jid(1), "solo_a", "mine"); await store.createReport("u2", jid(2), "solo_a", "theirs");
    const bad = (reason: string) => admin.query("INSERT INTO public.job_reports (job_id, user_id, template_id, reason, created_at) VALUES ($1, 'u1', 'solo_a', $2, 1)", [jid(3), reason]);
    await expect(bad("")).rejects.toThrow(/check constraint/);
    await expect(bad("x".repeat(201))).rejects.toThrow(/check constraint/);
    expect(await asApi("u1", async (c) => (await c.query("SELECT user_id FROM public.job_reports")).rows)).toEqual([{ user_id: "u1" }]);     // only its own row is visible
    await expect(asApi("u1", (c) => c.query("SELECT reason FROM public.job_reports"))).rejects.toThrow(/permission denied/);
  });
  it("the migration is idempotent (running it again changes nothing)", async () => {
    const sqlText = (await import("node:fs")).readFileSync(new URL("../../../infra/sql/008_reports.sql", import.meta.url), "utf8");
    await store.create("u1", job(1)); await store.createReport("u1", jid(1), "solo_a", "kept");
    await admin.query(sqlText);
    expect(await reports()).toHaveLength(1);
    expect((await admin.query("SELECT count(*)::int AS c FROM public.mytrend_schema_version WHERE version = 6")).rows[0].c).toBe(1);
  });
});
