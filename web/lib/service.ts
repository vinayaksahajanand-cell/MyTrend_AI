// The job service: PORT of worker/service.py `submit` and `status`, plus history and the video link. The ORDER of the checks is the same as in the worker, so a request that breaks
// several rules gets the same error code the worker's service would give. Photos are validated in memory, stored privately, and never logged.
import { ApiError } from "./errors";
import { idemKey, newJobId, photoSha, publicView, JOB_ID_RE, USER_RE, type PublicJob } from "./jobs";
import type { JobForm } from "./http";
import type { Runtime } from "./runtime";
import { OUTPUT_KEY_RE } from "./storage";
import { extensionFor, validateImage } from "./validation";
import { notifyQueued } from "./worker_port";

export async function submitJob(rt: Runtime, userId: string, f: JobForm): Promise<{ job: PublicJob; created: boolean }> {
  if (!USER_RE.test(userId)) throw new ApiError("INVALID_REQUEST", "bad user id");
  if (f.ageConfirmed !== true) throw new ApiError("AGE_NOT_CONFIRMED", "18+ confirmation missing");           // strict
  const tpl = f.templateId ? rt.catalog.get(f.templateId) : null;
  if (!tpl) throw new ApiError("UNKNOWN_TEMPLATE", "template not available");
  if (!f.photo) throw new ApiError("INVALID_REQUEST", "photo missing");
  const duo = tpl.faces === 2;
  if (duo) {
    if (!f.photo2) throw new ApiError("INVALID_REQUEST", "this template needs two photos");
    if (f.ageConfirmed2 !== true) throw new ApiError("AGE_NOT_CONFIRMED", "18+ confirmation for the second person missing");
  } else if (f.photo2 || f.ageConfirmed2 !== null) {
    throw new ApiError("INVALID_REQUEST", "this template takes one photo");
  }
  const [kind] = validateImage(f.photo);
  const sha = photoSha(f.photo);
  let kind2: "jpeg" | "png" | null = null;
  let sha2: string | undefined;
  if (duo) {
    [kind2] = validateImage(f.photo2!);
    sha2 = photoSha(f.photo2!);
    if (sha2 === sha) throw new ApiError("SAME_PHOTO", "both photos are identical");
  }
  const id = newJobId();
  const key = `uploads/${id}.${extensionFor(kind)}`;
  const key2 = duo ? `uploads/${id}_2.${extensionFor(kind2!)}` : null;
  const stored: string[] = [];
  try {
    await rt.storage.putBytes(key, f.photo); stored.push(key);
    if (key2) { await rt.storage.putBytes(key2, f.photo2!); stored.push(key2); }
  } catch {
    await dropAll(rt, stored);
    throw new ApiError("STORAGE_ERROR", "could not store upload");
  }
  let res: { jobId: string; created: boolean };
  try {
    res = await rt.store.create(userId, { id, templateId: tpl.id, idemKey: idemKey(userId, tpl.id, sha, sha2), inputKey: key, inputKey2: key2 });
  } catch (e) {
    await dropAll(rt, stored);                                                   // no job row -> no orphan photo
    throw e;
  }
  if (!res.created) await dropAll(rt, stored);                                   // duplicate: keep only the original upload(s)
  else await notifyQueued(rt, res.jobId);                                        // best effort, time-limited, id only: the database dispatcher works without it
  const row = await rt.store.getForUser(res.jobId, userId);
  if (!row) throw new ApiError("INTERNAL", "created job not readable");
  return { job: publicView(row), created: res.created };
}

async function dropAll(rt: Runtime, keys: string[]) {
  for (const k of keys) { try { await rt.storage.delete(k); } catch { /* the worker's janitor sweeps orphans */ } }
}

export async function jobStatus(rt: Runtime, userId: string, jobId: string): Promise<PublicJob> {
  if (!JOB_ID_RE.test(jobId)) throw new ApiError("NOT_FOUND", "bad job id");
  const row = await rt.store.getForUser(jobId, userId);
  if (!row) throw new ApiError("NOT_FOUND", "no such job for this user");           // another user's job looks exactly like a missing one
  return publicView(row);
}

export async function listJobs(rt: Runtime, userId: string, limit: number, cursor: string | null) {
  const page = await rt.store.listForUser(userId, limit, cursor);
  return { jobs: page.rows.map(publicView), next_cursor: page.nextCursor };
}

export async function videoLink(rt: Runtime, userId: string, jobId: string) {
  if (!JOB_ID_RE.test(jobId)) throw new ApiError("NOT_FOUND", "bad job id");
  const row = await rt.store.getForUser(jobId, userId);
  if (!row) throw new ApiError("NOT_FOUND", "no such job for this user");
  if (row.state !== "completed") {
    throw new ApiError("JOB_NOT_COMPLETED", row.state, 409, row.state === "failed" ? "This job failed; there is no video." : undefined);
  }
  // Retention: after the configured period the video is gone for the user even if the storage sweep has not run yet (the sweep only reclaims space).
  if (rt.videoRetentionSeconds && row.finished_at !== null && Date.now() / 1000 - row.finished_at > rt.videoRetentionSeconds) throw new ApiError("VIDEO_UNAVAILABLE", "past the retention period");
  if (!row.output_key || !OUTPUT_KEY_RE.test(row.output_key) || row.output_key !== `outputs/${row.id}.mp4`) throw new ApiError("VIDEO_UNAVAILABLE", "completed job without a valid output key");
  if (!(await rt.storage.exists(row.output_key))) throw new ApiError("VIDEO_UNAVAILABLE", "output object missing");
  const { url, expiresAt } = await rt.storage.signedGetUrl(row.output_key, rt.videoLinkTtlSeconds, `mytrend-${row.id}.mp4`);
  return { download_url: url, expires_at: expiresAt, content_type: "video/mp4" as const };
}

const REPORT_REASON_MAX = 200;
// Control characters (a NUL would make the database refuse the row) are refused; ordinary newlines and tabs are allowed.
const BAD_REASON_CHARS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;

/** "Report this video" (POST /v1/jobs/{id}/report). Only for the user's own job (another user's job looks exactly like a missing one). One report per user per job. */
export async function reportJob(rt: Runtime, userId: string, jobId: string, body: Record<string, unknown>): Promise<{ status: "received" }> {
  if (!JOB_ID_RE.test(jobId)) throw new ApiError("NOT_FOUND", "bad job id");
  const keys = Object.keys(body);
  const reason = typeof body.reason === "string" ? body.reason.trim() : "";
  if (keys.length !== 1 || keys[0] !== "reason" || !reason || [...reason].length > REPORT_REASON_MAX || BAD_REASON_CHARS.test(reason)) throw new ApiError("INVALID_REQUEST", "bad report body");
  const row = await rt.store.getForUser(jobId, userId);
  if (!row) throw new ApiError("NOT_FOUND", "no such job for this user");
  if (!(await rt.store.createReport(userId, row.id, row.template_id, reason))) throw new ApiError("NOT_FOUND", "no such job for this user");
  return { status: "received" };
}
