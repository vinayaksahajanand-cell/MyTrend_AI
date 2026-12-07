// The boundary between the API and whatever turns a queued job into a video. Today that boundary is the `jobs` table: the API INSERTs a queued row and the GPU worker (its own database role)
// claims it, renders, and writes progress / completion / failure to the same row; the API only reads. See docs/API_HANDOFF/WORKER_INTEGRATION.md for the exact contract.
// Dispatch (waking a worker for a queued job) is normally done by the DATABASE (pg_cron + pg_net, or scripts/dispatcher.py), so the default notifier does nothing.
// This port exists so a direct-dispatch backend can be plugged in LATER without touching the routes or the service: it is told only the job id (never a photo, a user id or a key), it is
// best-effort (the job is already stored; if the notification fails or is slow the job still gets picked up by the database dispatcher) and it can never fail or delay a submission.
import type { Runtime } from "./runtime";

export interface WorkerNotifier {
  readonly name: string;
  /** Called once after a NEW job row was stored. Must not throw for ordinary failures; the caller ignores anything it does throw. */
  jobQueued(event: { jobId: string }): Promise<void>;
  /** OPTIONAL richer call used by the dispatch layer (lib/worker_dispatch.ts): the worker's explicit answer instead of success/throw. */
  dispatch?(req: import("./worker_dispatch").DispatchRequest, signal: AbortSignal): Promise<import("./worker_dispatch").DispatchResult>;
}

/** The default: dispatch is done by the database, nothing to tell. */
export class NoopNotifier implements WorkerNotifier {
  readonly name = "database-dispatch";
  async jobQueued(): Promise<void> { /* the dispatcher finds the queued row */ }
}

export const NOTIFY_TIMEOUT_MS = 2000;

export async function notifyQueued(rt: Pick<Runtime, "worker">, jobId: string, timeoutMs = NOTIFY_TIMEOUT_MS): Promise<void> {
  if (!rt.worker) return;
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    await Promise.race([
      rt.worker.jobQueued({ jobId }),
      new Promise<void>((resolve) => { timer = setTimeout(resolve, timeoutMs); }),          // a slow notifier must not delay the response
    ]);
  } catch (e) {
    console.warn("worker_notify_failed", rt.worker.name, (e as Error)?.name ?? "unknown");        // class name only: messages can contain data
  } finally {
    if (timer) clearTimeout(timer);
  }
}
