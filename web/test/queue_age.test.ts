// QUEUE-AGE policy (Phase D): over-age QUEUED jobs are failed with EXPIRED by one guarded atomic step, their photos are deleted, nothing that is processing or finished is ever touched, and the policy is
// off by default and unavailable (documented) with PostgreSQL. Memory and SQLite stores; synthetic data only. UNIT tests (the real-database facts are in test/integration/pg_queue_age.test.ts).
import { readFileSync } from "node:fs";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { MemoryJobStore, type JobStore } from "../lib/db";
import { PostgresJobStore } from "../lib/db_pg";
import { SqliteJobStore } from "../lib/db_sqlite";
import { photoKeys, queueAgeFromEnv, startQueueAgeSweeper, sweepQueueAge } from "../lib/queue_age";
import { jobStatus, submitJob, videoLink } from "../lib/service";
import { DispatchCoordinator, FakeWorkerDispatcher } from "../lib/worker_dispatch";
import { makeEnv, png, type TestEnv } from "./helpers";

const nodeHasSqlite = !!(process as unknown as { getBuiltinModule?: (n: string) => unknown }).getBuiltinModule?.("node:sqlite");
const id24 = (n: number) => n.toString(16).padStart(24, "0");
const dirs: string[] = []; const envs: TestEnv[] = [];
afterEach(async () => { for (const e of envs.splice(0)) { await e.rt.store.close?.(); e.cleanup(); } for (const d of dirs.splice(0)) rmSync(d, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); });
const queue = (s: JobStore, n: number, user = "u1") => s.create(user, { id: id24(n), templateId: "solo_a", idemKey: "k" + n, inputKey: `uploads/${id24(n)}.png`, inputKey2: null });
const state = async (s: JobStore, n: number) => (await s.getForUser(id24(n), "u1"))!;
const quiet = () => {};

describe("MemoryJobStore.expireQueued", () => {
  it("fails only over-age QUEUED jobs; processing, completed and failed jobs are never touched, however old; a repeat finds nothing", async () => {
    let now = 1000; const s = new MemoryJobStore({ now: () => now });
    for (const n of [1, 2, 3, 4, 5]) await queue(s, n, "u" + n);                                  // one job per user: the per-user cap of active jobs does not apply
    s.setState(id24(2), { state: "processing", progress: 30 }); s.setState(id24(3), { state: "completed", progress: 100, finished_at: 1010, output_key: `outputs/${id24(3)}.mp4` });
    s.setState(id24(4), { state: "failed", error_code: "TIMEOUT", finished_at: 1010 });
    now = 1000 + 600; await queue(s, 6, "u6");                                                    // job 6 is young (created at +600)
    now = 1000 + 700;
    expect((await s.expireQueued(650, "EXPIRED")).sort()).toEqual([id24(1), id24(5)].sort());     // age 700: jobs 1 and 5 (queued, over 650); job 6 is only 100 s old
    const rows = (n: number) => s.rows.get(id24(n))!;
    expect([rows(1).state, rows(1).error_code, rows(1).finished_at]).toEqual(["failed", "EXPIRED", now]);
    expect([rows(2).state, rows(2).progress, rows(3).state, rows(4).error_code, rows(6).state]).toEqual(["processing", 30, "completed", "TIMEOUT", "queued"]);
    expect(await s.expireQueued(650, "EXPIRED")).toEqual([]);
  });
  it("the demo simulation is respected: a job that is logically processing or done (the row advances lazily) is not expired", async () => {
    let now = 5000; const s = new MemoryJobStore({ now: () => now, simulate: { speed: 1, onComplete: async (r) => `outputs/${r.id}.mp4` } });
    await queue(s, 1);
    now = 5000 + 8;                                                                                // logically processing (3 s to 13 s)
    expect(await s.expireQueued(5, "EXPIRED")).toEqual([]); expect((await state(s, 1)).state).toBe("processing");
    now = 5000 + 30;
    expect(await s.expireQueued(5, "EXPIRED")).toEqual([]); expect((await state(s, 1)).state).toBe("completed");
  });
});

(nodeHasSqlite ? describe : describe.skip)("SqliteJobStore.expireQueued", () => {
  const mk = (clock: { t: number }) => { const d = mkdtempSync(path.join(tmpdir(), "qa-")); dirs.push(d); return new SqliteJobStore(path.join(d, "jobs.sqlite"), () => clock.t); };
  const raw = (s: SqliteJobStore) => (s as unknown as { db: { prepare(q: string): { run(...p: unknown[]): unknown; get(...p: unknown[]): Record<string, unknown> } } }).db;
  it("is ONE guarded atomic step: only queued rows that were untouched for longer than the limit, ids returned, finished_at set, repeat finds nothing", async () => {
    const clock = { t: 10_000 }; const s = mk(clock);
    for (const n of [1, 2, 3, 4]) await queue(s, n, "u" + n);
    raw(s).prepare("UPDATE jobs SET state='processing' WHERE id=?").run(id24(2));
    raw(s).prepare("UPDATE jobs SET state='completed', progress=100, finished_at=1 WHERE id=?").run(id24(3));
    clock.t = 10_500; await queue(s, 5, "u5");                                                      // young
    clock.t = 10_700;
    expect(await s.expireQueued(600, "EXPIRED")).toEqual([id24(1), id24(4)]);                       // 700 s untouched: 1 and 4 (queued); 5 is 200 s old
    const get = (n: number) => raw(s).prepare("SELECT state, error_code, finished_at FROM jobs WHERE id=?").get(id24(n));
    expect(get(1)).toEqual({ state: "failed", error_code: "EXPIRED", finished_at: 10_700 }); expect(get(2).state).toBe("processing"); expect(get(3).state).toBe("completed"); expect(get(5).state).toBe("queued");
    expect(await s.expireQueued(600, "EXPIRED")).toEqual([]);
    await s.close();
  });
  it("age counts from the LAST update: a job the worker requeued or touched recently is not expired just because it was created long ago", async () => {
    const clock = { t: 20_000 }; const s = mk(clock); await queue(s, 1);
    clock.t = 29_000; raw(s).prepare("UPDATE jobs SET state='queued', updated_at=? WHERE id=?").run(29_000, id24(1));         // requeued by the worker 100 s ago (what worker/jobs.py does)
    clock.t = 29_100;
    expect(await s.expireQueued(600, "EXPIRED")).toEqual([]);
    clock.t = 30_000; expect(await s.expireQueued(600, "EXPIRED")).toEqual([id24(1)]);
    await s.close();
  });
  it("whoever acts first wins and the loser matches no row: expire-then-claim refuses the claim, claim-then-expire changes nothing", async () => {
    const clock = { t: 40_000 }; const s = mk(clock); await queue(s, 1); await queue(s, 2, "u2");
    clock.t = 41_000;
    const claim = (id: string) => Number((raw(s).prepare("UPDATE jobs SET state='processing', updated_at=? WHERE id=? AND state='queued'").run(clock.t, id) as { changes: number }).changes);
    expect(await s.expireQueued(600, "EXPIRED")).toEqual([id24(1), id24(2)]); expect(claim(id24(1))).toBe(0);      // expired first: the claim finds nothing queued
    await queue(s, 3, "u3"); clock.t = 41_000; expect(claim(id24(3))).toBe(1);                                      // claimed first ...
    clock.t = 43_000; expect(await s.expireQueued(600, "EXPIRED")).toEqual([]);                                     // ... so the expiry leaves it alone
    await s.close();
  });
});

describe("sweepQueueAge (state change, then photos)", () => {
  it("fails the over-age job and deletes ITS photos (jpg/png, one or two) and nothing else", async () => {
    const env = makeEnv({ install: false }); envs.push(env); let now = 100; env.rt.store = new MemoryJobStore({ now: () => now });
    await queue(env.rt.store, 1); await queue(env.rt.store, 2, "u2");
    for (const k of [...photoKeys(id24(1)), ...photoKeys(id24(2))]) await env.storage.putBytes(k, Buffer.from("synthetic"));
    await env.storage.putBytes(`outputs/${id24(1)}.mp4`, Buffer.from("video"));
    now = 100 + 5000; await queue(env.rt.store, 3, "u3");                                                            // job 3 is young
    await env.storage.putBytes(`uploads/${id24(3)}.png`, Buffer.from("young"));
    const logs: [string, Record<string, unknown>][] = [];
    expect((await sweepQueueAge(env.rt.store, env.storage, 3600, (e, f) => logs.push([e, f]))).sort()).toEqual([id24(1), id24(2)]);
    for (const k of [...photoKeys(id24(1)), ...photoKeys(id24(2))]) expect(await env.storage.exists(k), k).toBe(false);
    expect(await env.storage.exists(`outputs/${id24(1)}.mp4`)).toBe(true);                                           // an output is never a photo
    expect(await env.storage.exists(`uploads/${id24(3)}.png`)).toBe(true); expect((await env.rt.store.getForUser(id24(3), "u3"))!.state).toBe("queued");
    expect(logs.map((l) => l[0])).toEqual(["queue_age_expired", "queue_age_expired"]); expect(JSON.stringify(logs)).not.toMatch(/uploads|u1|synthetic/);
  });
  it("a photo that cannot be deleted never undoes the expiry and never throws; a failing store changes nothing and never throws", async () => {
    let now = 0; const s = new MemoryJobStore({ now: () => now }); await queue(s, 1); now = 10_000;
    const logs: [string, Record<string, unknown>][] = [];
    const broken = { delete: async () => { throw new Error("bucket down: secret-host"); } };
    expect(await sweepQueueAge(s, broken, 100, (e, f) => logs.push([e, f]))).toEqual([id24(1)]);
    expect((await state(s, 1)).state).toBe("failed"); expect(logs[0][1]).toMatchObject({ job: id24(1), photo_delete_failures: 4 }); expect(JSON.stringify(logs)).not.toContain("secret-host");
    const badStore = { expireQueued: async () => { throw new Error("db down: secret-dsn"); } };
    const l2: [string, unknown][] = []; expect(await sweepQueueAge(badStore, broken, 100, (e, f) => l2.push([e, f]))).toEqual([]);
    expect(l2).toEqual([["queue_age_sweep_failed", { stage: "state" }]]);
  });
  it("END TO END: a job the worker ACCEPTED but never claimed ends EXPIRED with the user-safe message, no video, no photo, and can no longer be claimed", async () => {
    const env = makeEnv({ install: false }); envs.push(env); let now = 1_000_000; env.rt.store = new MemoryJobStore({ now: () => now });
    const w = new FakeWorkerDispatcher([{ status: "accepted" }]); env.rt.dispatcher = new DispatchCoordinator(w, env.rt.store, { sleep: async () => {}, log: quiet });
    const a = await submitJob(env.rt, "u1", { templateId: "solo_a", ageConfirmed: true, ageConfirmed2: null, photo: png(7), photo2: null }); const id = a.job.job_id;
    await new Promise((r) => setTimeout(r, 25)); expect(w.calls.length).toBe(1);                                    // accepted ...
    expect(await env.storage.exists(`uploads/${id}.png`)).toBe(true);
    now += 3600 + 1;                                                                                                // ... and then nothing for over an hour
    expect(await sweepQueueAge(env.rt.store, env.storage, 3600, quiet)).toEqual([id]);
    expect(await jobStatus(env.rt, "u1", id)).toMatchObject({ state: "failed", category: "service", can_retry: true, message: "This request took too long and was cancelled. Please try again." });
    await expect(videoLink(env.rt, "u1", id)).rejects.toMatchObject({ code: "JOB_NOT_COMPLETED" });
    expect(await env.storage.exists(`uploads/${id}.png`)).toBe(false);
    expect((env.rt.store as MemoryJobStore).rows.get(id)!.state).toBe("failed");                                    // a late claim by the worker would find no queued job
  });
});

describe("configuration: queueAgeFromEnv", () => {
  const store = new MemoryJobStore();
  it("is OFF unless QUEUE_MAX_AGE_SECONDS is set (the default keeps the demo mode and every existing setup unchanged)", () => {
    expect(queueAgeFromEnv({}, store)).toEqual({}); expect(queueAgeFromEnv({ QUEUE_MAX_AGE_SECONDS: "" }, store)).toEqual({});
  });
  it("valid values give the config (sweep every 60 s by default); invalid or out-of-range values are refused with a clear error", () => {
    expect(queueAgeFromEnv({ QUEUE_MAX_AGE_SECONDS: "900" }, store).config).toEqual({ maxAgeSeconds: 900, intervalSeconds: 60 });
    expect(queueAgeFromEnv({ QUEUE_MAX_AGE_SECONDS: "60", QUEUE_SWEEP_SECONDS: "5" }, store).config).toEqual({ maxAgeSeconds: 60, intervalSeconds: 5 });
    for (const bad of ["59", "604801", "abc", "1.5", "-1"]) expect(() => queueAgeFromEnv({ QUEUE_MAX_AGE_SECONDS: bad }, store), bad).toThrow(/QUEUE_MAX_AGE_SECONDS must be a whole number from 60 to 604800/);
    for (const bad of ["4", "3601", "x"]) expect(() => queueAgeFromEnv({ QUEUE_MAX_AGE_SECONDS: "900", QUEUE_SWEEP_SECONDS: bad }, store), bad).toThrow(/QUEUE_SWEEP_SECONDS/);
  });
  it("PostgreSQL: unavailable. The API's store has no expireQueued, the setting is ignored with a warning, nothing is expired", async () => {
    const pg = new PostgresJobStore("postgres://x:y@127.0.0.1:1/none");
    try {
      expect(typeof (pg as unknown as { expireQueued?: unknown }).expireQueued).toBe("undefined");
      const r = queueAgeFromEnv({ QUEUE_MAX_AGE_SECONDS: "900" }, pg);
      expect(r.config).toBeUndefined(); expect(r.warning).toContain("PostgreSQL API role has no UPDATE right"); expect(r.warning).toContain("mytrend_expire_old");
    } finally { await pg.close(); }
  });
  it("the SQL says why: the API role has no UPDATE on jobs and no EXECUTE on the expiry function; only the worker role may run mytrend_expire_old (read-only check of the files, nothing applied)", () => {
    const sql = (f: string) => readFileSync(path.resolve(__dirname, "..", "..", "infra", "sql", f), "utf8");
    const api = sql("007_api.sql") + sql("009_delete.sql");
    expect(api).not.toMatch(/GRANT[^;]*\bUPDATE\b[^;]*TO mytrend_api/i); expect(api).not.toMatch(/mytrend_expire_old[^;]*mytrend_api/i);
    expect(sql("001_jobs.sql")).toMatch(/GRANT EXECUTE ON FUNCTION public\.mytrend_expire_old\(double precision\) TO mytrend_worker/);
    expect(sql("001_jobs.sql")).toMatch(/REVOKE ALL ON FUNCTION public\.mytrend_expire_old\(double precision\) FROM PUBLIC/);
  });
});

describe("startQueueAgeSweeper", () => {
  it("sweeps on a timer, runs only ONE sweeper per process (a second start replaces the first), and stop() ends it", async () => {
    const calls = { a: 0, b: 0 };
    const mkStore = (k: "a" | "b") => ({ expireQueued: async () => { calls[k]++; return []; } });
    const quietLog = () => {};
    const first = startQueueAgeSweeper(mkStore("a"), { delete: async () => {} }, { maxAgeSeconds: 60, intervalSeconds: 0.04 }, quietLog);
    await new Promise((r) => setTimeout(r, 150)); expect(calls.a).toBeGreaterThanOrEqual(2);
    const second = startQueueAgeSweeper(mkStore("b"), { delete: async () => {} }, { maxAgeSeconds: 60, intervalSeconds: 0.04 }, quietLog);
    const aAtSwitch = calls.a; await new Promise((r) => setTimeout(r, 150));
    expect(calls.a).toBe(aAtSwitch); expect(calls.b).toBeGreaterThanOrEqual(2);                       // the first no longer runs
    second.stop(); const bAtStop = calls.b; await new Promise((r) => setTimeout(r, 120)); expect(calls.b).toBe(bAtStop);
    first.stop();                                                                                      // stopping an already replaced sweeper is harmless
  });
});
