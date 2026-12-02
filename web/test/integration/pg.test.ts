// The PostgreSQL job store (role mytrend_api) against a REAL throwaway PostgreSQL 16 (scripts/run_web_tests.py starts it and exports the DSNs). Skipped without them.
import { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import * as jobRoute from "../../app/v1/jobs/[id]/route";
import * as videoRoute from "../../app/v1/jobs/[id]/video/route";
import * as jobs from "../../app/v1/jobs/route";
import * as media from "../../app/v1/media/[token]/route";
import { PostgresJobStore } from "../../lib/db_pg";
import { ApiError } from "../../lib/errors";
import { call, form, makeEnv, mint, png, type TestEnv } from "../helpers";

const ADMIN = process.env.MYTREND_TEST_PG_ADMIN_DSN, API = process.env.MYTREND_TEST_PG_API_DSN;
const d = ADMIN && API ? describe : describe.skip;
const jid = (n: number) => n.toString(16).padStart(24, "0");

d("PostgresJobStore (real database, least-privilege role)", () => {
  let admin: Client; let store: PostgresJobStore;
  beforeAll(async () => { admin = new Client({ connectionString: ADMIN }); await admin.connect(); store = new PostgresJobStore(API!); });
  afterAll(async () => { await store.close(); await admin.end(); });
  beforeEach(async () => { await admin.query("TRUNCATE public.jobs"); });
  const job = (n: number, o: Partial<{ idem: string; two: boolean }> = {}) => ({ id: jid(n), templateId: "solo_a", idemKey: o.idem ?? `idem-${n}`, inputKey: `uploads/${jid(n)}.png`, inputKey2: o.two ? `uploads/${jid(n)}_2.png` : null });

  it("creates a queued job, reads it back with the right types, and stores the photo keys the worker will read", async () => {
    expect(await store.create("u1", job(1, { two: true }))).toEqual({ jobId: jid(1), created: true });
    const row = await store.getForUser(jid(1), "u1");
    expect(row).toMatchObject({ id: jid(1), user_id: "u1", template_id: "solo_a", state: "queued", progress: 0, error_code: null, output_key: null, finished_at: null });
    expect(typeof row!.created_at).toBe("number");
    expect(row!.created_at).toBeGreaterThan(1.7e9);
    const raw = (await admin.query("SELECT input_key, input_key_2, attempts, input_deleted FROM public.jobs WHERE id = $1", [jid(1)])).rows[0];
    expect(raw).toEqual({ input_key: `uploads/${jid(1)}.png`, input_key_2: `uploads/${jid(1)}_2.png`, attempts: 0, input_deleted: 0 });
  });

  it("an identical live request returns the existing job; a failed job's key can be used again", async () => {
    await store.create("u1", job(1, { idem: "same" }));
    expect(await store.create("u1", job(2, { idem: "same" }))).toEqual({ jobId: jid(1), created: false });
    await admin.query("UPDATE public.jobs SET state = 'failed' WHERE id = $1", [jid(1)]);
    expect(await store.create("u1", job(3, { idem: "same" }))).toEqual({ jobId: jid(3), created: true });
  });

  it("enforces the per-user cap of 2 active jobs, frees a slot on completion, and does not affect another user", async () => {
    await store.create("u1", job(1)); await store.create("u1", job(2));
    await expect(store.create("u1", job(3))).rejects.toMatchObject({ code: "TOO_MANY_JOBS" });
    await store.create("u2", job(4));
    await admin.query("UPDATE public.jobs SET state = 'completed' WHERE id = $1", [jid(1)]);
    expect((await store.create("u1", job(5))).created).toBe(true);
  });

  it("holds the cap under PARALLEL submissions (advisory lock): 8 at once -> exactly 2 created", async () => {
    const rs = await Promise.allSettled(Array.from({ length: 8 }, (_, i) => store.create("u1", job(100 + i))));
    expect(rs.filter((r) => r.status === "fulfilled" && (r as PromiseFulfilledResult<any>).value.created).length).toBe(2);
    expect(rs.filter((r) => r.status === "rejected" && ((r as PromiseRejectedResult).reason as ApiError).code === "TOO_MANY_JOBS").length).toBe(6);
    expect(Number((await admin.query("SELECT count(*) AS c FROM public.jobs")).rows[0].c)).toBe(2);
  });

  it("collapses PARALLEL identical requests into one job", async () => {
    const rs = await Promise.all(Array.from({ length: 5 }, (_, i) => store.create("u1", job(200 + i, { idem: "race" }))));
    expect(rs.filter((r) => r.created).length).toBe(1);
    expect(new Set(rs.map((r) => r.jobId)).size).toBe(1);
  });

  it("keeps users apart: another user cannot read a job, even by id", async () => {
    await store.create("u1", job(1));
    expect(await store.getForUser(jid(1), "u2")).toBeNull();
    expect((await store.listForUser("u2", 10, null)).rows).toEqual([]);
  });

  it("lists newest first and walks the pages with a cursor, in the same order as the in-memory store", async () => {
    for (let i = 1; i <= 5; i++) { await store.create("u1", job(i)); await admin.query("UPDATE public.jobs SET state = 'completed', created_at = $2 WHERE id = $1", [jid(i), 1000 + i]); }
    await store.create("u2", job(9)); await admin.query("UPDATE public.jobs SET state = 'completed' WHERE id = $1", [jid(9)]);
    const seen: string[] = []; let cursor: string | null = null;
    do { const p = await store.listForUser("u1", 2, cursor); seen.push(...p.rows.map((r) => r.id)); cursor = p.nextCursor; } while (cursor);
    expect(seen).toEqual([5, 4, 3, 2, 1].map(jid));
  });

  it("ties on created_at are ordered by id and never skipped or repeated across pages", async () => {
    for (let i = 1; i <= 4; i++) { await store.create("u1", job(i)); await admin.query("UPDATE public.jobs SET state = 'completed', created_at = 5000 WHERE id = $1", [jid(i)]); }
    const seen: string[] = []; let cursor: string | null = null;
    do { const p = await store.listForUser("u1", 3, cursor); seen.push(...p.rows.map((r) => r.id)); cursor = p.nextCursor; } while (cursor);
    expect(seen).toEqual([4, 3, 2, 1].map(jid));
  });

  it("a database that cannot be reached is SERVICE_UNAVAILABLE and the public message leaks nothing", async () => {
    const dead = new PostgresJobStore("postgresql://mytrend_api:pw@127.0.0.1:1/none");
    try {
      await dead.getForUser(jid(1), "u1");
      throw new Error("should have failed");
    } catch (e) {
      expect(e).toBeInstanceOf(ApiError);
      expect((e as ApiError).code).toBe("SERVICE_UNAVAILABLE");
      expect((e as ApiError).publicMessage).not.toMatch(/127\.0\.0\.1|mytrend_api|pw|ECONN/);
    } finally { await dead.close(); }
    expect(await dead.ping()).toBe(false);
    expect(await store.ping()).toBe(true);
  });
});

d("the whole HTTP flow on the real database", () => {
  let admin: Client; let env: TestEnv; let tok: string;
  beforeAll(async () => { admin = new Client({ connectionString: ADMIN }); await admin.connect(); });
  afterAll(async () => { await admin.end(); });
  beforeEach(async () => {
    await admin.query("TRUNCATE public.jobs");
    env = makeEnv({ install: false });
    env.rt.store = new PostgresJobStore(API!);
    (await import("../../lib/runtime")).setRuntimeForTests(env.rt);
    tok = await mint("11111111-1111-4111-8111-111111111111");
  });
  it("submit -> poll -> (worker finishes) -> link -> download, with another user locked out", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(3) }) });
    expect(r.status).toBe(202);
    const id = r.body.job.job_id as string;
    expect((await call(jobRoute.GET, "GET", "/x", { token: tok, params: { id } })).body.state).toBe("queued");
    await admin.query("UPDATE public.jobs SET state = 'processing', progress = 40 WHERE id = $1", [id]);
    expect((await call(jobRoute.GET, "GET", "/x", { token: tok, params: { id } })).body).toMatchObject({ state: "processing", progress: 40 });
    await env.storage.putBytes(`outputs/${id}.mp4`, Buffer.from("....ftyp-real-flow-video"));
    await admin.query("UPDATE public.jobs SET state = 'completed', progress = 100, output_key = $2, finished_at = 123.5 WHERE id = $1", [id, `outputs/${id}.mp4`]);
    const link = await call(videoRoute.GET, "GET", "/x", { token: tok, params: { id } });
    expect(link.status).toBe(200);
    const t = link.body.download_url.split("/v1/media/")[1];
    expect((await call(media.GET, "GET", "/x", { params: { token: t } })).text).toContain("real-flow-video");
    const other = await mint("22222222-2222-4222-8222-222222222222");
    expect((await call(jobRoute.GET, "GET", "/x", { token: other, params: { id } })).status).toBe(404);
    expect((await call(videoRoute.GET, "GET", "/x", { token: other, params: { id } })).status).toBe(404);
    await env.rt.store.close(); env.cleanup();
  });
});
