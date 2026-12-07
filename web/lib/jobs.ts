// Job helpers shared by the service and the stores. PORT of worker/jobs.py (new_job_id, public_view) and the idempotency keys of worker/service.py.
import { createHash, randomBytes } from "node:crypto";
import { categoryOf, isWorkerCode, userMessage, type Category } from "./errors";

export const USER_RE = /^[A-Za-z0-9_-]{1,64}$/;          // same rule as worker/service.py USER_RE
export const JOB_ID_RE = /^[0-9a-f]{24}$/;

export type JobState = "queued" | "processing" | "completed" | "failed";

/** The columns the API role may read (see infra/sql/007_api.sql). `output_key` and `error_code` are INTERNAL: they never reach a response. */
export interface JobRow {
  id: string;
  user_id: string;
  template_id: string;
  state: JobState;
  progress: number;
  error_code: string | null;
  output_key: string | null;
  created_at: number;          // Unix seconds (decimal), as the worker stores it
  finished_at: number | null;
}

export interface PublicJob {
  job_id: string;
  template_id: string;
  state: JobState;
  progress: number;
  message: string;
  created_at: number;
  finished_at: number | null;
  category?: Category;
  can_retry?: boolean;
  /** Completed jobs only, when a retention period is configured: Unix seconds after which the video link answers 410. Added by the service layer (not part of the worker's public_view). */
  video_expires_at?: number;
}

export function newJobId(): string {
  return randomBytes(12).toString("hex");
}

const sha256 = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
export const photoSha = (b: Buffer) => sha256(b);

/** Idempotency key: identical to worker/service.py (a two-person key includes both photo hashes IN ORDER, so swapping the photos is a different job). */
export function idemKey(userId: string, templateId: string, sha: string, sha2?: string): string {
  return sha256(sha2 === undefined ? `${userId}|${templateId}|${sha}` : `${userId}|${templateId}|${sha}|${sha2}`);
}

/** What an end user may see: whitelisted fields only. Port of worker/jobs.py public_view. */
export function publicView(row: JobRow): PublicJob {
  const s = row.state;
  let message: string;
  if (s === "queued") message = "Your video is waiting in line.";
  else if (s === "processing") message = "Creating your video.";
  else if (s === "completed") message = "Your video is ready.";
  else message = userMessage(isWorkerCode(row.error_code) ? row.error_code : "INTERNAL");
  const view: PublicJob = {
    job_id: row.id, template_id: row.template_id, state: s, progress: Math.trunc(Number(row.progress)), message,
    created_at: row.created_at, finished_at: row.finished_at,
  };
  if (s === "failed") {
    view.category = categoryOf(isWorkerCode(row.error_code) ? row.error_code : "INTERNAL");
    view.can_retry = true;
  }
  return view;
}
