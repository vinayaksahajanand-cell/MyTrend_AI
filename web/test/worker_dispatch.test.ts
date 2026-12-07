// Real-worker dispatch layer: accept/reject, one dispatch per job, timeout, bounded retries, guarded state update, service wiring, env wiring. Synthetic data and fakes only.
import { mkdtempSync, rmSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import type { AddressInfo } from "node:net";
import { afterEach, describe, expect, it } from "vitest";
import { MemoryJobStore } from "../lib/db";
import { SqliteJobStore } from "../lib/db_sqlite";
import { dispatcherFromEnv } from "../lib/runtime";
import { submitJob } from "../lib/service";
import { DispatchCoordinator, FakeWorkerDispatcher } from "../lib/worker_dispatch";
import { LocalHttpNotifier } from "../lib/worker_http";
import { NoopNotifier } from "../lib/worker_port";
import { makeEnv, png } from "./helpers";

const dirs: string[] = []; const servers: Server[] = [];
afterEach(() => { for (const s of servers.splice(0)) s.close(); for (const d of dirs.splice(0)) rmSync(d, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); });
const id = (n: number) => n.toString(16).padStart(24, "0");
const req = (n: number) => ({ jobId: id(n), templateId: "solo_a", config: { faces: 1 as const } });
const noSleep = async () => {};
const mk = (script: ConstructorParameters<typeof FakeWorkerDispatcher>[0], store: MemoryJobStore, o = {}) => {
  const logs: [string, Record<string, unknown>][] = []; const w = new FakeWorkerDispatcher(script);
  return { w, logs, c: new DispatchCoordinator(w, store, { sleep: noSleep, log: (e, f) => logs.push([e, f]), ...o }) };
};
const queue = async (s: MemoryJobStore, n: number) => { await s.create("u1", { id: id(n), templateId: "solo_a", idemKey: "k" + n, inputKey: `uploads/${id(n)}.jpg`, inputKey2: null }); };

describe("DispatchCoordinator", () => {
  it("accepted: one call, job untouched", async () => {
    const s = new MemoryJobStore(); await queue(s, 1);
    const { c, w } = mk([{ status: "accepted" }], s);
    expect(await c.dispatch(req(1))).toEqual({ outcome: "accepted", attempts: 1 });
    expect(w.calls).toHaveLength(1);
    expect((await s.getForUser(id(1), "u1"))!.state).toBe("queued");
  });

  it("rejected: no retry, job is failed with DISPATCH_FAILED", async () => {
    const s = new MemoryJobStore(); await queue(s, 1);
    const { c, w } = mk([{ status: "rejected", reason: "template_unknown" }], s);
    expect(await c.dispatch(req(1))).toEqual({ outcome: "rejected", attempts: 1, stateUpdated: true });
    expect(w.calls).toHaveLength(1);
    expect(await s.getForUser(id(1), "u1")).toMatchObject({ state: "failed", error_code: "DISPATCH_FAILED" });
  });

  it("a rejection never overwrites a job the worker already claimed or finished", async () => {
    const s = new MemoryJobStore(); await queue(s, 1); s.setState(id(1), { state: "processing", progress: 40 });
    const { c } = mk([{ status: "rejected", reason: "late" }], s);
    expect(await c.dispatch(req(1))).toMatchObject({ outcome: "rejected", stateUpdated: false });
    expect((await s.getForUser(id(1), "u1"))!.state).toBe("processing");
  });

  it("unavailable, then accepted: retries with doubling backoff", async () => {
    const s = new MemoryJobStore(); await queue(s, 1); const waits: number[] = [];
    const { c, w } = mk(["throw", { status: "unavailable" }, { status: "accepted" }], s, { sleep: async (ms: number) => { waits.push(ms); }, backoffMs: 100 });
    expect(await c.dispatch(req(1))).toEqual({ outcome: "accepted", attempts: 3 });
    expect(w.calls).toHaveLength(3); expect(waits).toEqual([100, 200]);
  });

  it("gives up after maxAttempts and leaves the job queued (no failure is invented)", async () => {
    const s = new MemoryJobStore(); await queue(s, 1);
    const { c, w } = mk([{ status: "unavailable" }], s, { maxAttempts: 4 });
    expect(await c.dispatch(req(1))).toEqual({ outcome: "gave_up", attempts: 4 });
    expect(w.calls).toHaveLength(4);
    expect((await s.getForUser(id(1), "u1"))!.state).toBe("queued");
  });

  it("an attempt that hangs is cut off by the timeout", async () => {
    const s = new MemoryJobStore(); await queue(s, 1);
    const { c, w } = mk(["hang"], s, { attemptTimeoutMs: 60, maxAttempts: 2 });
    const t0 = Date.now();
    expect(await c.dispatch(req(1))).toEqual({ outcome: "gave_up", attempts: 2 });
    expect(Date.now() - t0).toBeLessThan(1500); expect(w.calls).toHaveLength(2);
  });

  it("duplicate dispatch of one job id contacts the worker once, concurrently or later", async () => {
    const s = new MemoryJobStore(); await queue(s, 1);
    const { c, w } = mk([{ status: "accepted" }], s);
    const [a, b] = await Promise.all([c.dispatch(req(1)), c.dispatch(req(1))]);
    expect(a).toBe(b); await c.dispatch(req(1));
    expect(w.calls).toHaveLength(1);
  });

  it("logs the job id and fixed words only: no thrown message, no odd reason text", async () => {
    const s = new MemoryJobStore(); await queue(s, 1); await queue(s, 2);
    const a = mk(["throw", { status: "accepted" }], s); await a.c.dispatch(req(1));
    const b = mk([{ status: "rejected", reason: "C:\\secret\\path with spaces" }], s); await b.c.dispatch(req(2));
    const text = JSON.stringify([...a.logs, ...b.logs]);
    expect(text).not.toMatch(/secret|boom|u1|uploads/); expect(text).toContain("unspecified");
  });

  it("store failure while recording a rejection never throws", async () => {
    const c = new DispatchCoordinator(new FakeWorkerDispatcher([{ status: "rejected", reason: "x" }]), { failQueued: async () => { throw new Error("db down"); } }, { sleep: noSleep, log: () => {} });
    expect(await c.dispatch(req(1))).toEqual({ outcome: "rejected", attempts: 1, stateUpdated: false });
  });

  it("remembers a bounded number of finished ids", async () => {
    const s = new MemoryJobStore(); const { c, w } = mk([{ status: "accepted" }], s, { maxRemembered: 2 });
    for (const n of [1, 2, 3]) await c.dispatch(req(n));
    await Promise.resolve(); await c.dispatch(req(1));
    expect(w.calls).toHaveLength(4);                                   // id 1 was forgotten, so it is dispatched again
  });
});

describe("SqliteJobStore.failQueued", () => {
  it("fails only a queued row", async () => {
    const d = mkdtempSync(path.join(tmpdir(), "wd-")); dirs.push(d);
    const s = new SqliteJobStore(path.join(d, "j.sqlite"));
    await s.create("u1", { id: id(1), templateId: "solo_a", idemKey: "k1", inputKey: "uploads/a.jpg", inputKey2: null });
    expect(await s.failQueued(id(1), "DISPATCH_FAILED")).toBe(true);
    expect(await s.getForUser(id(1), "u1")).toMatchObject({ state: "failed", error_code: "DISPATCH_FAILED" });
    expect((await s.getForUser(id(1), "u1"))!.finished_at).not.toBeNull();
    expect(await s.failQueued(id(1), "DISPATCH_FAILED")).toBe(false);          // already failed
    expect(await s.failQueued(id(9), "DISPATCH_FAILED")).toBe(false);          // missing
    await s.close();
  });
});

describe("LocalHttpNotifier.dispatch maps answers", () => {
  const server = async (status: number | "hang") => {
    const srv = createServer((_req, res) => { if (status === "hang") return; res.statusCode = status; res.end("{}"); });
    servers.push(srv); await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
    return new LocalHttpNotifier(`http://127.0.0.1:${(srv.address() as AddressInfo).port}/`, fetch, 200);
  };
  it("202 accepted, 400/404/422 rejected, 429/500/503 and a hang unavailable", async () => {
    const sig = new AbortController().signal;
    expect(await (await server(202)).dispatch(req(1), sig)).toEqual({ status: "accepted" });
    for (const st of [400, 404, 422]) expect(await (await server(st)).dispatch(req(1), sig)).toEqual({ status: "rejected", reason: `http_${st}` });
    for (const st of [408, 429, 500, 503]) expect(await (await server(st)).dispatch(req(1), sig)).toEqual({ status: "unavailable" });
    expect(await (await server("hang")).dispatch(req(1), sig)).toEqual({ status: "unavailable" });
    const dead = new LocalHttpNotifier("http://127.0.0.1:1/", fetch, 200);
    expect(await dead.dispatch(req(1), sig)).toEqual({ status: "unavailable" });
  });
});

describe("dispatcherFromEnv", () => {
  const loop = new LocalHttpNotifier("http://127.0.0.1:1/");
  it("is off by default (demo mode)", () => { expect(dispatcherFromEnv({}, false, new NoopNotifier(), new MemoryJobStore())).toBeUndefined(); });
  it("on: needs an accept/reject adapter and a store that can fail a job; refused in production; bad numbers refused", () => {
    expect(dispatcherFromEnv({ WORKER_DISPATCH: "on" }, false, loop, new MemoryJobStore())).toBeInstanceOf(DispatchCoordinator);
    expect(() => dispatcherFromEnv({ WORKER_DISPATCH: "on" }, false, new NoopNotifier(), new MemoryJobStore())).toThrow(/local-http/);
    expect(() => dispatcherFromEnv({ WORKER_DISPATCH: "on" }, false, loop, { } as never)).toThrow(/API_STORE/);
    expect(() => dispatcherFromEnv({ WORKER_DISPATCH: "on" }, true, loop, new MemoryJobStore())).toThrow(/production/);
    expect(() => dispatcherFromEnv({ WORKER_DISPATCH: "yes" }, false, loop, new MemoryJobStore())).toThrow(/off or on/);
    expect(() => dispatcherFromEnv({ WORKER_DISPATCH: "on", DISPATCH_MAX_ATTEMPTS: "0" }, false, loop, new MemoryJobStore())).toThrow(/DISPATCH_MAX_ATTEMPTS/);
  });
});

describe("submitJob wiring", () => {
  const form = (photo: Buffer, tpl = "solo_a") => ({ templateId: tpl, ageConfirmed: true, ageConfirmed2: null, photo, photo2: null });
  const settle = () => new Promise((r) => setTimeout(r, 20));
  it("dispatches a NEW job once with template and faces, never an identical resubmit; the photo is not part of the request", async () => {
    const env = makeEnv({ install: false });
    const w = new FakeWorkerDispatcher([{ status: "accepted" }]);
    env.rt.dispatcher = new DispatchCoordinator(w, env.store, { sleep: noSleep, log: () => {} });
    const a = await submitJob(env.rt, "u1", form(png(1)));
    const b = await submitJob(env.rt, "u1", form(png(1)));
    await settle();
    expect([a.created, b.created, b.job.job_id]).toEqual([true, false, a.job.job_id]);
    expect(w.calls).toEqual([{ jobId: a.job.job_id, templateId: "solo_a", config: { faces: 1 } }]);
    env.cleanup();
  });
  it("a worker that rejects fails the job reliably; the submission itself still succeeds", async () => {
    const env = makeEnv({ install: false });
    env.rt.dispatcher = new DispatchCoordinator(new FakeWorkerDispatcher([{ status: "rejected", reason: "busy_policy" }]), env.store, { sleep: noSleep, log: () => {} });
    const a = await submitJob(env.rt, "u1", form(png(2)));
    expect(a.job.state).toBe("queued");
    await settle();
    expect(await env.store.getForUser(a.job.job_id, "u1")).toMatchObject({ state: "failed", error_code: "DISPATCH_FAILED" });
    env.cleanup();
  });
  it("an unreachable worker never fails or delays the submission; the job stays queued", async () => {
    const env = makeEnv({ install: false });
    env.rt.dispatcher = new DispatchCoordinator(new FakeWorkerDispatcher(["throw"]), env.store, { sleep: noSleep, log: () => {}, maxAttempts: 2 });
    const t0 = Date.now(); const a = await submitJob(env.rt, "u1", form(png(3)));
    expect(Date.now() - t0).toBeLessThan(1000); await settle();
    expect((await env.store.getForUser(a.job.job_id, "u1"))!.state).toBe("queued");
    env.cleanup();
  });
  it("without a dispatcher (demo mode) behaviour is unchanged", async () => {
    const env = makeEnv({ install: false });
    const a = await submitJob(env.rt, "u1", form(png(4)));
    expect(a.job.state).toBe("queued"); env.cleanup();
  });
});
