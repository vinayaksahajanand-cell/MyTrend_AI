// The worker notification port: told once per NEW job, id only, best effort (never fails or delays a submission), absent/no-op by default.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as jobs from "../app/v1/jobs/route";
import { NOTIFY_TIMEOUT_MS, NoopNotifier, notifyQueued, type WorkerNotifier } from "../lib/worker_port";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const U1 = "11111111-1111-4111-8111-111111111111";
let env: TestEnv; let t1: string;
beforeEach(async () => { env = makeEnv(); t1 = await mint(U1); });
afterEach(() => { env.cleanup(); vi.restoreAllMocks(); });
const submit = (seed = 1) => call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(seed) }) });
const recorder = () => { const events: unknown[] = []; const n: WorkerNotifier = { name: "test", async jobQueued(e) { events.push(e); } }; return { n, events }; };

describe("worker notifier", () => {
  it("is told exactly once per NEW job with only the job id (no photo, user id, key or template)", async () => {
    const { n, events } = recorder(); env.rt.worker = n;
    const a = await submit(1);
    expect(a.status).toBe(202);
    expect(events).toEqual([{ jobId: a.body.job.job_id }]);
    expect(Object.keys(events[0] as object)).toEqual(["jobId"]);
  });
  it("is not told about an identical repeat (the existing job is returned) or about a refused request", async () => {
    const { n, events } = recorder(); env.rt.worker = n;
    await submit(1);
    expect((await submit(1)).status).toBe(200);
    expect((await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "nope", age_confirmed: "true" }, { photo: png(2) }) })).status).toBe(404);
    expect(events).toHaveLength(1);
  });
  it("a notifier that throws never fails the submission, and the failure is logged without its message", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    env.rt.worker = { name: "boom", async jobQueued() { throw new Error("secret-token-in-message"); } };
    const r = await submit(1);
    expect(r.status).toBe(202);
    const out = warn.mock.calls.flat().join(" ");
    expect(out).toContain("worker_notify_failed boom Error");
    expect(out).not.toContain("secret-token");
  });
  it("a notifier that hangs delays the answer by at most the timeout", async () => {
    vi.useFakeTimers();
    try {
      let called = false;
      const rt = { worker: { name: "slow", jobQueued: () => { called = true; return new Promise<void>(() => undefined); } } };
      const p = notifyQueued(rt, "a".repeat(24));
      await vi.advanceTimersByTimeAsync(NOTIFY_TIMEOUT_MS + 1);
      await p;
      expect(called).toBe(true);
    } finally { vi.useRealTimers(); }
  });
  it("works without a notifier and with the default no-op notifier", async () => {
    expect((await submit(1)).status).toBe(202);
    env.rt.worker = new NoopNotifier();
    expect((await submit(2)).status).toBe(202);
    expect(new NoopNotifier().name).toBe("database-dispatch");
  });
});
