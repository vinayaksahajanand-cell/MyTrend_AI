// FAKE WORKER LIFECYCLE (Phase C): a scripted fake worker drives the real job store through the lifecycle the GPU worker follows (accept, claim, processing, progress, completion) and through its
// failure modes (rejection, unavailable, timeout, crash, invalid response, duplicate dispatch), on BOTH development stores (memory and SQLite). The API side under test: DispatchCoordinator, submitJob,
// jobStatus, videoLink. Synthetic files only; no network, no worker process, no Pod. The worker-side steps use the same guarded updates the real worker uses (claim only a QUEUED job, progress only
// while processing, complete only from processing). These are UNIT tests: the integration with the real Python worker is test/integration/dispatch_chain.test.ts.
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { MemoryJobStore, type JobStore } from "../lib/db";
import { SqliteJobStore } from "../lib/db_sqlite";
import { jobStatus, submitJob, videoLink } from "../lib/service";
import { DispatchCoordinator, FakeWorkerDispatcher, type DispatchRequest, type DispatchResult, type WorkerDispatcher } from "../lib/worker_dispatch";
import { makeEnv, png, type TestEnv } from "./helpers";

const nodeHasSqlite = !!(process as unknown as { getBuiltinModule?: (n: string) => unknown }).getBuiltinModule?.("node:sqlite");
const VIDEO = Buffer.from("....ftypmp42-fake-lifecycle-video");
const noSleep = async () => {};
const settle = () => new Promise((r) => setTimeout(r, 25));
const id24 = (n: number) => n.toString(16).padStart(24, "0");
const dirs: string[] = []; const envs: TestEnv[] = [];
afterEach(async () => { for (const e of envs.splice(0)) { await e.rt.store.close?.(); e.cleanup(); } for (const d of dirs.splice(0)) rmSync(d, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); });

type Kind = "memory" | "sqlite";
function setup(kind: Kind): TestEnv {
  const env = makeEnv({ install: false }); envs.push(env);
  if (kind === "sqlite") { const d = mkdtempSync(path.join(tmpdir(), "wl-")); dirs.push(d); env.rt.store = new SqliteJobStore(path.join(d, "jobs.sqlite")); }
  return env;
}
/** What the GPU worker does to the job row, with ITS guards (never the API's role). */
function workerOps(env: TestEnv) {
  const store = env.rt.store; const t = () => Date.now() / 1000;
  const db = (store as unknown as { db?: { prepare(s: string): { run(...p: unknown[]): { changes?: number | bigint } } } }).db;
  const mem = store as MemoryJobStore;
  const changed = (r: { changes?: number | bigint }) => Number(r.changes ?? 0) > 0;
  return {
    async claim(id: string) { if (db) return changed(db.prepare("UPDATE jobs SET state='processing', attempts=attempts+1, worker_id='fake', started_at=?, updated_at=?, progress=0 WHERE id=? AND state='queued'").run(t(), t(), id)); const r = mem.rows.get(id); if (r?.state !== "queued") return false; r.state = "processing"; r.progress = 0; return true; },
    async progress(id: string, pct: number) { if (db) return changed(db.prepare("UPDATE jobs SET progress=MAX(progress, ?), updated_at=? WHERE id=? AND state='processing'").run(pct, t(), id)); const r = mem.rows.get(id); if (r?.state !== "processing") return false; r.progress = Math.max(r.progress, pct); return true; },
    async complete(id: string) {
      await env.storage.putBytes(`outputs/${id}.mp4`, VIDEO);
      if (db) return changed(db.prepare("UPDATE jobs SET state='completed', progress=100, output_key=?, finished_at=?, updated_at=? WHERE id=? AND state='processing'").run(`outputs/${id}.mp4`, t(), t(), id));
      const r = mem.rows.get(id); if (r?.state !== "processing") return false; Object.assign(r, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: t() }); return true;
    },
  };
}
const form = (photo: Buffer, tpl = "solo_a") => ({ templateId: tpl, ageConfirmed: true, ageConfirmed2: null, photo, photo2: null });
const view = (env: TestEnv, id: string) => jobStatus(env.rt, "u1", id);
const coord = (w: WorkerDispatcher, store: JobStore, o = {}) => { const logs: [string, Record<string, unknown>][] = []; return { logs, c: new DispatchCoordinator(w, store, { sleep: noSleep, log: (e, f) => logs.push([e, f]), ...o }) }; };
const queue = (store: JobStore, n: number) => store.create("u1", { id: id24(n), templateId: "solo_a", idemKey: "k" + n, inputKey: `uploads/${id24(n)}.jpg`, inputKey2: null });
const dreq = (n: number): DispatchRequest => ({ jobId: id24(n), templateId: "solo_a", config: { faces: 1 } });

const kinds: Kind[] = nodeHasSqlite ? ["memory", "sqlite"] : ["memory"];
describe.each(kinds)("fake worker lifecycle on the %s store", (kind) => {
  it("ACCEPTANCE, CLAIM, PROCESSING, PROGRESS, COMPLETION: the app sees each step and gets the video", async () => {
    const env = setup(kind); const w = new FakeWorkerDispatcher([{ status: "accepted" }]);
    env.rt.dispatcher = coord(w, env.rt.store).c;
    const a = await submitJob(env.rt, "u1", form(png(1))); const id = a.job.job_id; await settle();
    expect(w.calls).toEqual([{ jobId: id, templateId: "solo_a", config: { faces: 1 } }]);                     // accepted: one call
    expect(await view(env, id)).toMatchObject({ state: "queued", progress: 0, message: "Your video is waiting in line." });        // accepted but not yet claimed
    const ops = workerOps(env);
    expect(await ops.claim(id)).toBe(true);                                                                   // the worker claims it
    expect(await view(env, id)).toMatchObject({ state: "processing", progress: 0, message: "Creating your video." });
    const seen: number[] = [];
    for (const p of [15, 40, 40, 25, 80]) { await ops.progress(id, p); seen.push((await view(env, id)).progress); }
    expect(seen).toEqual([15, 40, 40, 40, 80]);                                                               // progress never goes back
    expect(await ops.claim(id)).toBe(false);                                                                  // a second claim of a processing job is refused
    expect(await ops.complete(id)).toBe(true);
    expect(await view(env, id)).toMatchObject({ state: "completed", progress: 100, message: "Your video is ready." });
    const link = await videoLink(env.rt, "u1", id);
    expect([link.content_type, typeof link.download_url]).toEqual(["video/mp4", "string"]);
    expect(await ops.progress(id, 10)).toBe(false);                                                           // nothing moves a finished job
  });

  it("REJECTION: the job fails reliably with the fixed service message, can never be claimed afterwards, and has no video", async () => {
    const env = setup(kind); env.rt.dispatcher = coord(new FakeWorkerDispatcher([{ status: "rejected", reason: "busy_policy" }]), env.rt.store).c;
    const a = await submitJob(env.rt, "u1", form(png(2))); await settle();
    expect(await view(env, a.job.job_id)).toMatchObject({ state: "failed", category: "service", can_retry: true, message: "We couldn't create your video this time. Please try again in a little while." });
    expect(await workerOps(env).claim(a.job.job_id)).toBe(false);
    await expect(videoLink(env.rt, "u1", a.job.job_id)).rejects.toMatchObject({ code: "JOB_NOT_COMPLETED", status: 409, publicMessage: "This job failed; there is no video." });
  });

  it("UNAVAILABLE WORKER: the job stays queued (nothing invented), and the worker's own poll can still claim and finish it", async () => {
    const env = setup(kind); const w = new FakeWorkerDispatcher(["throw"]); const { c } = coord(w, env.rt.store, { maxAttempts: 3 });
    env.rt.dispatcher = c;
    const a = await submitJob(env.rt, "u1", form(png(3))); const id = a.job.job_id; await settle();
    expect(w.calls.length).toBe(3);                                                                           // bounded retries
    expect(await c.dispatch({ jobId: id, templateId: "solo_a", config: { faces: 1 } })).toEqual({ outcome: "gave_up", attempts: 3 });
    expect((await view(env, id)).state).toBe("queued");
    const ops = workerOps(env); expect(await ops.claim(id)).toBe(true); await ops.progress(id, 60); await ops.complete(id);   // picked up without any dispatch
    expect((await view(env, id)).state).toBe("completed");
  });

  it("WORKER CRASH mid-processing: the API never fails or changes a processing job (recovery belongs to the worker's lease and the database), duplicates change nothing", async () => {
    const env = setup(kind); const w = new FakeWorkerDispatcher([{ status: "accepted" }]); const { c } = coord(w, env.rt.store);
    env.rt.dispatcher = c;
    const a = await submitJob(env.rt, "u1", form(png(4))); const id = a.job.job_id; await settle();
    const ops = workerOps(env); await ops.claim(id); await ops.progress(id, 40);                              // ... and the worker dies here
    expect(await env.rt.store.failQueued?.(id, "DISPATCH_FAILED")).toBe(false);                               // the rejection path cannot touch it
    expect(await env.rt.store.expireQueued?.(0, "EXPIRED")).toEqual([]);                                      // neither can the queue-age policy
    await c.dispatch({ jobId: id, templateId: "solo_a", config: { faces: 1 } }); await settle();
    expect(w.calls.length).toBe(1);
    expect(await view(env, id)).toMatchObject({ state: "processing", progress: 40, message: "Creating your video." });
  });
});

describe("worker answers that are not valid", () => {
  const garbage: [string, unknown][] = [["null", null], ["undefined", undefined], ["a string", "accepted"], ["a number", 42], ["an empty object", {}], ["an unknown status", { status: "SECRET-STATUS-TEXT" }], ["an array", [{ status: "accepted" }]]];
  it.each(garbage)("%s counts as UNAVAILABLE: retried, never accepted, never fails the job, never throws, nothing odd is logged", async (_label, bad) => {
    const env = setup("memory"); await queue(env.rt.store, 1);
    const w = new FakeWorkerDispatcher([bad as never]); const { c, logs } = coord(w, env.rt.store, { maxAttempts: 2 });
    expect(await c.dispatch(dreq(1))).toEqual({ outcome: "gave_up", attempts: 2 });
    expect(w.calls.length).toBe(2);
    expect((await env.rt.store.getForUser(id24(1), "u1"))!.state).toBe("queued");
    expect(JSON.stringify(logs)).not.toContain("SECRET");
    expect(logs.map((l) => l[0])).not.toContain("dispatch_accepted");
  });
  it("a rejection without a usable reason is still a rejection (word 'unspecified'); a non-string reason is never logged", async () => {
    const env = setup("memory"); await queue(env.rt.store, 2); await queue(env.rt.store, 3);
    const a = coord(new FakeWorkerDispatcher([{ status: "rejected" } as never]), env.rt.store);
    expect(await a.c.dispatch(dreq(2))).toMatchObject({ outcome: "rejected", stateUpdated: true });
    const b = coord(new FakeWorkerDispatcher([{ status: "rejected", reason: { secret: "x" } } as never]), env.rt.store);
    expect(await b.c.dispatch(dreq(3))).toMatchObject({ outcome: "rejected", stateUpdated: true });
    expect(JSON.stringify([a.logs, b.logs])).toContain("unspecified"); expect(JSON.stringify([a.logs, b.logs])).not.toContain("secret");
    expect((await env.rt.store.getForUser(id24(2), "u1"))!.error_code).toBe("DISPATCH_FAILED");
  });
});

describe("TIMEOUT", () => {
  it("every attempt that hangs is cut off after its timeout with an abort signal; the job stays queued and the outcome is gave_up", async () => {
    const env = setup("memory"); await queue(env.rt.store, 1);
    const signals: AbortSignal[] = [];
    const hang: WorkerDispatcher = { name: "hang", dispatch: (_r, s) => { signals.push(s); return new Promise<DispatchResult>(() => {}); } };      // never answers, never rejects
    const { c } = coord(hang, env.rt.store, { maxAttempts: 2, attemptTimeoutMs: 60 });
    const t0 = Date.now(); const out = await c.dispatch(dreq(1)); const ms = Date.now() - t0;
    expect(out).toEqual({ outcome: "gave_up", attempts: 2 });
    expect(signals.length).toBe(2); expect(signals.every((s) => s.aborted)).toBe(true);
    expect(ms).toBeGreaterThanOrEqual(110); expect(ms).toBeLessThan(2000);
    expect((await env.rt.store.getForUser(id24(1), "u1"))!.state).toBe("queued");
  });
});

describe("DUPLICATE DISPATCH", () => {
  it("eight concurrent dispatches of one job contact the worker once and share one result; a later one too; another job is independent", async () => {
    const env = setup("memory"); await queue(env.rt.store, 1); await queue(env.rt.store, 2);
    const w = new FakeWorkerDispatcher([{ status: "accepted" }]); const { c } = coord(w, env.rt.store);
    const results = await Promise.all(Array.from({ length: 8 }, () => c.dispatch(dreq(1))));
    expect(new Set(results.map((r) => JSON.stringify(r))).size).toBe(1); expect(w.calls.length).toBe(1);
    await c.dispatch(dreq(1)); expect(w.calls.length).toBe(1);
    await c.dispatch(dreq(2)); expect(w.calls.map((x) => x.jobId)).toEqual([id24(1), id24(2)]);
  });
  it("a duplicate after the job was claimed and finished still does not contact the worker or change the job", async () => {
    const env = setup("memory"); await queue(env.rt.store, 1);
    const w = new FakeWorkerDispatcher([{ status: "accepted" }]); const { c } = coord(w, env.rt.store);
    await c.dispatch(dreq(1)); const ops = workerOps(env); await ops.claim(id24(1)); await ops.complete(id24(1));
    await c.dispatch(dreq(1));
    expect(w.calls.length).toBe(1); expect((await env.rt.store.getForUser(id24(1), "u1"))!.state).toBe("completed");
  });
});
