// A WorkerNotifier for a worker running ON THIS COMPUTER (worker/local_server.py). It tells the worker "job <id> is queued" with the same tiny event the RunPod handler takes:
// {"input": {"job_id": "<24 hex>"}}. LOOPBACK ONLY: the URL must be http://127.0.0.1, http://localhost or http://[::1]; anything else is refused when the runtime is built, so this adapter can
// never reach RunPod, a Pod or any paid service (those need the owner's explicit approval and a different adapter). Best effort like every notifier: a failure is logged by the
// caller, the job row is already stored and the worker's own poll loop picks up a job whose notification was lost.
import type { DispatchResult } from "./worker_dispatch";
import type { WorkerNotifier } from "./worker_port";

const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"]);

export function parseLoopbackUrl(raw: string): URL {
  let u: URL;
  try { u = new URL(raw); } catch { throw new Error("WORKER_NOTIFY_URL is not a valid URL"); }
  if (u.protocol !== "http:") throw new Error("WORKER_NOTIFY_URL must use http:// (it is a local connection)");
  if (!LOOPBACK.has(u.hostname)) throw new Error("WORKER_NOTIFY_URL must point to this computer (127.0.0.1, localhost or [::1]); remote workers are not allowed here");
  if (u.username || u.password) throw new Error("WORKER_NOTIFY_URL must not contain credentials");
  return u;
}

export class LocalHttpNotifier implements WorkerNotifier {
  readonly name = "local-http";
  private readonly url: string;
  constructor(url: string, private readonly fetchImpl: typeof fetch = fetch, private readonly timeoutMs = 1500) { this.url = parseLoopbackUrl(url).toString(); }

  async jobQueued({ jobId }: { jobId: string }): Promise<void> {
    const res = await this.fetchImpl(this.url, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ input: { job_id: jobId } }), signal: AbortSignal.timeout(this.timeoutMs), redirect: "error",
    });
    if (!res.ok) throw new Error(`worker answered ${res.status}`);       // only the status: the caller logs the class name, never a message
  }

  /** The dispatch layer's view of the same call: 2xx = accepted; 4xx = the worker refuses this job (final); 5xx, timeout, connection error = unavailable (retry). The wire body is unchanged
   *  (job id only): the worker reads the template and photos from the job row, so template/config in the request are not sent. */
  async dispatch({ jobId }: { jobId: string }, signal: AbortSignal): Promise<DispatchResult> {
    try {
      const res = await this.fetchImpl(this.url, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ input: { job_id: jobId } }), signal: AbortSignal.any([signal, AbortSignal.timeout(this.timeoutMs)]), redirect: "error",
      });
      if (res.ok) return { status: "accepted" };
      if (res.status >= 400 && res.status < 500 && res.status !== 408 && res.status !== 429) return { status: "rejected", reason: `http_${res.status}` };
      return { status: "unavailable" };
    } catch { return { status: "unavailable" }; }
  }
}
