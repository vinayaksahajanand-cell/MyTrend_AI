// Real-worker DISPATCH layer (API side). It sits on top of the notifier port (lib/worker_port.ts) and adds what a bare "tell the worker" call lacks:
//   * an explicit answer from the worker: accepted / rejected / unavailable,
//   * ONE dispatch per job id (a repeat call returns the first one's result, so a job is never sent twice),
//   * a timeout per attempt and a bounded number of retries with backoff (only for "unavailable"; a rejection is final),
//   * a reliable job state: a REJECTED job is moved queued -> failed (DISPATCH_FAILED) with a guarded update that cannot touch a job the worker already claimed.
// Demo mode is untouched: no dispatcher is built unless WORKER_DISPATCH=on (see runtime.ts), and the in-memory simulation never needs one.
// The REAL remote worker interface does not exist here: `WorkerDispatcher` is the labelled adapter boundary. Shipped adapters: the loopback adapter (lib/worker_http.ts, this computer only)
// and `FakeWorkerDispatcher` below (tests). Nothing here can reach RunPod or any paid service. Logs carry the job id and fixed words only, never photos, user ids, keys or error messages.
import type { JobStore } from "./db";

/** What a worker needs to know about a job. Never a photo, a user id or a storage key: the worker reads those from the job row itself. */
export interface DispatchRequest {
  jobId: string;
  templateId: string;
  /** Rendering configuration derived from the template (not from the client). */
  config: { faces: 1 | 2 };
}

export type DispatchResult =
  | { status: "accepted" }
  | { status: "rejected"; reason: string }       // the worker will not take this job (final: no retry)
  | { status: "unavailable" };                    // timeout, connection problem or a 5xx answer (retryable)

export interface WorkerDispatcher {
  readonly name: string;
  dispatch(req: DispatchRequest, signal: AbortSignal): Promise<DispatchResult>;
}

export type DispatchOutcome =
  | { outcome: "accepted"; attempts: number }
  | { outcome: "rejected"; attempts: number; stateUpdated: boolean }
  | { outcome: "gave_up"; attempts: number };     // job stays queued: the worker's own poll / the database dispatcher can still pick it up

export interface DispatchOptions {
  maxAttempts?: number;          // default 3
  attemptTimeoutMs?: number;     // default 2000
  backoffMs?: number;            // base, doubled each retry; default 250
  sleep?: (ms: number) => Promise<void>;
  log?: (event: string, fields: Record<string, string | number | boolean>) => void;
  maxRemembered?: number;        // how many finished job ids are remembered for duplicate protection; default 2000
}

const defaultLog = (event: string, f: Record<string, string | number | boolean>) => console.log(event, JSON.stringify(f));
/** An adapter's answer is untrusted: anything that is not exactly one of the three documented shapes (null, a string, an unknown status, ...) counts as `unavailable` (retryable, nothing is changed). */
function normalize(r: unknown): DispatchResult {
  if (r === null || typeof r !== "object") return { status: "unavailable" };
  const s = (r as { status?: unknown }).status;
  if (s === "accepted" || s === "unavailable") return { status: s };
  if (s === "rejected") { const why = (r as { reason?: unknown }).reason; return { status: "rejected", reason: typeof why === "string" ? why : "unspecified" }; }
  return { status: "unavailable" };
}
const reasonWord = (r: string) => (/^[a-z0-9_]{1,40}$/.test(r) ? r : "unspecified");        // only a short fixed word is ever logged

export class DispatchCoordinator {
  private readonly seen = new Map<string, Promise<DispatchOutcome>>();
  private readonly maxAttempts: number;
  private readonly timeoutMs: number;
  private readonly backoff: number;
  private readonly sleep: (ms: number) => Promise<void>;
  private readonly log: NonNullable<DispatchOptions["log"]>;
  private readonly maxRemembered: number;

  constructor(private readonly worker: WorkerDispatcher, private readonly store: Pick<JobStore, "failQueued">, o: DispatchOptions = {}) {
    this.maxAttempts = Math.max(1, Math.min(10, o.maxAttempts ?? 3));
    this.timeoutMs = Math.max(50, o.attemptTimeoutMs ?? 2000);
    this.backoff = Math.max(0, o.backoffMs ?? 250);
    this.sleep = o.sleep ?? ((ms) => new Promise((r) => setTimeout(r, ms)));
    this.log = o.log ?? defaultLog;
    this.maxRemembered = o.maxRemembered ?? 2000;
  }

  get adapter(): string { return this.worker.name; }

  /** Dispatches a job at most once per job id. Never throws. A second call for the same id returns the same result without contacting the worker. */
  dispatch(req: DispatchRequest): Promise<DispatchOutcome> {
    const prior = this.seen.get(req.jobId);
    if (prior) { this.log("dispatch_duplicate_ignored", { job: req.jobId }); return prior; }
    const run = this.run(req).catch((): DispatchOutcome => ({ outcome: "gave_up", attempts: 0 }));      // defensive: the caller must never see a throw
    this.seen.set(req.jobId, run);
    void run.then(() => { while (this.seen.size > this.maxRemembered) this.seen.delete(this.seen.keys().next().value as string); });
    return run;
  }

  private async attempt(req: DispatchRequest): Promise<DispatchResult> {
    const ctl = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      return normalize(await Promise.race([
        this.worker.dispatch(req, ctl.signal),
        new Promise<DispatchResult>((resolve) => { timer = setTimeout(() => { ctl.abort(); resolve({ status: "unavailable" }); }, this.timeoutMs); }),
      ]));
    } catch {
      return { status: "unavailable" };                                       // an adapter that throws counts as unreachable; its message is never logged
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  private async run(req: DispatchRequest): Promise<DispatchOutcome> {
    for (let n = 1; n <= this.maxAttempts; n++) {
      const res = await this.attempt(req);
      if (res.status === "accepted") {
        this.log("dispatch_accepted", { job: req.jobId, adapter: this.worker.name, attempts: n });
        return { outcome: "accepted", attempts: n };
      }
      if (res.status === "rejected") {
        let stateUpdated = false;
        try { stateUpdated = (await this.store.failQueued?.(req.jobId, "DISPATCH_FAILED")) === true; } catch { /* the job stays queued; logged below */ }
        this.log("dispatch_rejected", { job: req.jobId, adapter: this.worker.name, attempts: n, reason: reasonWord(res.reason), state_updated: stateUpdated });
        return { outcome: "rejected", attempts: n, stateUpdated };
      }
      this.log("dispatch_unavailable", { job: req.jobId, adapter: this.worker.name, attempt: n, of: this.maxAttempts });
      if (n < this.maxAttempts) await this.sleep(this.backoff * 2 ** (n - 1));
    }
    this.log("dispatch_gave_up", { job: req.jobId, adapter: this.worker.name, attempts: this.maxAttempts });
    return { outcome: "gave_up", attempts: this.maxAttempts };
  }
}

/** Test double: answers from a script (one entry per call, the last one repeats), records every request. Not wired anywhere in production. */
export class FakeWorkerDispatcher implements WorkerDispatcher {
  readonly name = "fake";
  readonly calls: DispatchRequest[] = [];
  constructor(private readonly script: (DispatchResult | "hang" | "throw")[] = [{ status: "accepted" }]) {}
  async dispatch(req: DispatchRequest, signal: AbortSignal): Promise<DispatchResult> {
    const step = this.script[Math.min(this.calls.length, this.script.length - 1)];
    this.calls.push(req);
    if (step === "throw") throw new Error("boom with secret detail");
    if (step === "hang") return new Promise<DispatchResult>((_, reject) => signal.addEventListener("abort", () => reject(new Error("aborted"))));
    return step;
  }
}
