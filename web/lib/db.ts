// Job store interface + the in-memory implementation (tests and the no-GPU staging). The PostgreSQL implementation is in db_pg.ts.
// Semantics are those of worker/store_pg.py `create` (idempotent per live key, per-user active cap) and `get_for_user`; list-by-user is new (the worker never needed it).
import { ApiError } from "./errors";
import { LIMITS } from "./validation";
import type { JobRow } from "./jobs";

/** The user's declarations for one photo (migration 015). Only built when the deployment has a consent wording version; a "no" never gets here (the service refuses the job first). */
export interface ConsentRecord { slot: 1 | 2; photoSha256: string; wordingVersion: string }
export interface NewJob { id: string; templateId: string; idemKey: string; inputKey: string; inputKey2: string | null; consent?: ConsentRecord[] }
export interface Page { rows: JobRow[]; nextCursor: string | null }

export interface JobStore {
  /** {jobId, true} when created; {id of the existing live job, false} for an identical live idempotency key. Throws TOO_MANY_JOBS at the per-user limit. */
  create(userId: string, job: NewJob): Promise<{ jobId: string; created: boolean }>;
  /** The job ONLY if it belongs to the user. */
  getForUser(jobId: string, userId: string): Promise<JobRow | null>;
  /** The user's jobs, newest first, keyset-paginated by an opaque cursor. */
  listForUser(userId: string, limit: number, cursor: string | null): Promise<Page>;
  /** Records "report this video" for a job of THIS user. One report per user per job: a repeat changes nothing. Returns false when the job is not the user's. */
  createReport(userId: string, jobId: string, templateId: string, reason: string): Promise<boolean>;
  /** Deletes the job row ONLY if it belongs to the user AND is finished (completed or failed): an active job is never deleted. true = a row was deleted, false = nothing matched (already gone,
   *  another user's, or still active). Reports about the job are kept (moderation records). The caller removes the output video FIRST and calls this second. */
  deleteForUser(jobId: string, userId: string): Promise<boolean>;
  /** OPTIONAL, development stores only (the production API database role is read-only on jobs): moves a job that is STILL queued to failed with a worker error code. Guarded: a job the worker
   *  already claimed (processing or finished) is never touched. true = the row was changed. Used when a worker REJECTS a dispatch (lib/worker_dispatch.ts). */
  failQueued?(jobId: string, errorCode: string): Promise<boolean>;
  /** OPTIONAL, development stores only (the production API database role cannot update jobs): QUEUE-AGE policy. Fails every job that has been waiting in `queued` for MORE than `olderThanSeconds`
   *  (memory: since it was created; SQLite: since its last update, which the worker refreshes whenever it claims, requeues or reports progress) with a worker error code, in ONE guarded atomic step: a
   *  job that is processing or finished is never touched, and a job the worker claims at the same moment is either claimed or failed, never both. Returns the ids that were changed. */
  expireQueued?(olderThanSeconds: number, errorCode: string): Promise<string[]>;
  ping(): Promise<boolean>;
  close(): Promise<void>;
}

// ---- cursor: opaque to the app, [created_at, id] inside. A forged cursor can only move within the caller's own rows (the query always filters by user).
export function encodeCursor(createdAt: number, id: string): string {
  return Buffer.from(JSON.stringify([createdAt, id])).toString("base64url");
}
export function decodeCursor(c: string): [number, string] {
  try {
    const v = JSON.parse(Buffer.from(c, "base64url").toString("utf8"));
    if (Array.isArray(v) && v.length === 2 && typeof v[0] === "number" && Number.isFinite(v[0]) && typeof v[1] === "string" && /^[0-9a-f]{24}$/.test(v[1])) return [v[0], v[1]];
  } catch { /* fall through */ }
  throw new ApiError("INVALID_REQUEST", "bad cursor");
}

export interface MemoryOptions {
  now?: () => number;
  /** DEV/STAGING simulation without a GPU: a job advances by age (queued 3 s, processing 10 s, then completed). `onComplete` lets the caller write the output video. */
  simulate?: { speed: number; failure?: (row: JobRow) => string | null; onComplete?: (row: JobRow) => Promise<string> };
}

export class MemoryJobStore implements JobStore {
  readonly rows = new Map<string, JobRow & { idem_key: string; input_key: string; input_key_2: string | null }>();
  readonly consents = new Map<string, ConsentRecord[]>();                       // job id -> records (tests and the no-GPU staging; PostgreSQL stores them in public.photo_consent)
  constructor(private readonly opt: MemoryOptions = {}) {}
  private now() { return (this.opt.now ?? (() => Date.now() / 1000))(); }

  private async refresh(r: JobRow & { idem_key: string }) {
    const sim = this.opt.simulate;
    if (!sim || r.state === "completed" || r.state === "failed") return;
    const age = (this.now() - r.created_at) * sim.speed;
    if (age < 3) { r.state = "queued"; r.progress = 0; return; }
    if (age < 13) { r.state = "processing"; r.progress = Math.trunc(((age - 3) / 10) * 95); return; }
    const fail = sim.failure?.(r) ?? null;
    r.finished_at = r.created_at + 13 / sim.speed;
    if (fail) { r.state = "failed"; r.error_code = fail; r.progress = 60; return; }
    r.output_key = sim.onComplete ? await sim.onComplete(r) : `outputs/${r.id}.mp4`;
    r.state = "completed"; r.progress = 100; r.error_code = null;
  }

  async create(userId: string, j: NewJob) {
    for (const r of this.rows.values()) await this.refresh(r);
    for (const r of this.rows.values()) if (r.idem_key === j.idemKey && r.state !== "failed") return { jobId: r.id, created: false };
    const active = [...this.rows.values()].filter((r) => r.user_id === userId && (r.state === "queued" || r.state === "processing")).length;
    if (active >= LIMITS.maxActivePerUser) throw new ApiError("TOO_MANY_JOBS", `user has ${active} active jobs`);
    const t = this.now();
    this.rows.set(j.id, { id: j.id, user_id: userId, template_id: j.templateId, state: "queued", progress: 0, error_code: null, output_key: null, created_at: t, finished_at: null,
                          idem_key: j.idemKey, input_key: j.inputKey, input_key_2: j.inputKey2 });
    if (j.consent) this.consents.set(j.id, j.consent);
    return { jobId: j.id, created: true };
  }

  async getForUser(jobId: string, userId: string) {
    const r = this.rows.get(jobId);
    if (!r || r.user_id !== userId) return null;
    await this.refresh(r);
    return strip(r);
  }

  async listForUser(userId: string, limit: number, cursor: string | null): Promise<Page> {
    for (const r of this.rows.values()) await this.refresh(r);
    let mine = [...this.rows.values()].filter((r) => r.user_id === userId).sort((a, b) => b.created_at - a.created_at || (a.id < b.id ? 1 : -1));
    if (cursor) { const [t, id] = decodeCursor(cursor); mine = mine.filter((r) => r.created_at < t || (r.created_at === t && r.id < id)); }
    const page = mine.slice(0, limit);
    const more = mine.length > limit;
    return { rows: page.map(strip), nextCursor: more ? encodeCursor(page[page.length - 1].created_at, page[page.length - 1].id) : null };
  }

  readonly reports: { job_id: string; user_id: string; template_id: string; reason: string; created_at: number }[] = [];
  async createReport(userId: string, jobId: string, templateId: string, reason: string) {
    const r = this.rows.get(jobId);
    if (!r || r.user_id !== userId) return false;
    if (!this.reports.some((x) => x.job_id === jobId && x.user_id === userId)) this.reports.push({ job_id: jobId, user_id: userId, template_id: templateId, reason, created_at: this.now() });
    return true;
  }

  async deleteForUser(jobId: string, userId: string) {
    const r = this.rows.get(jobId);
    if (!r || r.user_id !== userId) return false;
    await this.refresh(r);
    if (r.state !== "completed" && r.state !== "failed") return false;
    return this.rows.delete(jobId);
  }

  async failQueued(jobId: string, errorCode: string) {
    const r = this.rows.get(jobId);
    if (!r || r.state !== "queued") return false;
    r.state = "failed"; r.error_code = errorCode; r.finished_at = this.now();
    return true;
  }

  async expireQueued(olderThanSeconds: number, errorCode: string) {
    const out: string[] = [];
    for (const r of this.rows.values()) {
      await this.refresh(r);                                                       // the demo simulation advances lazily: a row that is logically processing or done is not "queued"
      if (r.state === "queued" && this.now() - r.created_at > olderThanSeconds) { r.state = "failed"; r.error_code = errorCode; r.finished_at = this.now(); out.push(r.id); }
    }
    return out;
  }

  // ---- test/simulation helpers (what the worker does to the row in production)
  setState(jobId: string, patch: Partial<JobRow>) { Object.assign(this.rows.get(jobId)!, patch); }
  async ping() { return true; }
  async close() { /* nothing */ }
}

function strip(r: JobRow & { idem_key?: string; input_key?: string; input_key_2?: string | null }): JobRow {
  return { id: r.id, user_id: r.user_id, template_id: r.template_id, state: r.state, progress: r.progress, error_code: r.error_code, output_key: r.output_key, created_at: r.created_at, finished_at: r.finished_at };
}
