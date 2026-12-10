// The job service: PORT of worker/service.py `submit` and `status`, plus history and the video link. The ORDER of the checks is the same as in the worker, so a request that breaks
// several rules gets the same error code the worker's service would give. Photos are validated in memory, stored privately, and never logged.
import { ApiError } from "./errors";
import { idemKey, newJobId, photoSha, publicView, JOB_ID_RE, USER_RE, type JobRow, type PublicJob } from "./jobs";
import type { JobForm } from "./http";
import type { Runtime } from "./runtime";
import { OUTPUT_KEY_RE } from "./storage";
import { extensionFor, validateImage } from "./validation";
import { notifyQueued } from "./worker_port";

export async function submitJob(rt: Runtime, userId: string, f: JobForm, partnerKey: string | null = null): Promise<{ job: PublicJob; created: boolean }> {
  if (!USER_RE.test(userId)) throw new ApiError("INVALID_REQUEST", "bad user id");
  if (f.ageConfirmed !== true) throw new ApiError("AGE_NOT_CONFIRMED", "18+ confirmation missing");           // strict
  const tpl = f.templateId ? rt.catalog.get(f.templateId, partnerKey) : null;      // a partner's own template is usable only with that partner's key
  if (!tpl) throw new ApiError("UNKNOWN_TEMPLATE", "template not available");
  if (!f.photo) throw new ApiError("INVALID_REQUEST", "photo missing");
  const duo = tpl.faces === 2;
  if (duo) {
    if (!f.photo2) throw new ApiError("INVALID_REQUEST", "this template needs two photos");
    if (f.ageConfirmed2 !== true) throw new ApiError("AGE_NOT_CONFIRMED", "18+ confirmation for the second person missing");
  } else if (f.photo2 || f.ageConfirmed2 !== null) {
    throw new ApiError("INVALID_REQUEST", "this template takes one photo");
  }
  if (rt.consentWording) {                                                                                      // production MVP declaration: 18+ (above) AND "I own this face / have permission from the person shown", once per person
    if (f.rightsConfirmed !== true) throw new ApiError("CONSENT_NOT_CONFIRMED", "photo ownership/permission confirmation missing");
    if (duo && f.rightsConfirmed2 !== true) throw new ApiError("CONSENT_NOT_CONFIRMED", "photo ownership/permission confirmation for the second person missing");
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
    res = await rt.store.create(userId, { id, templateId: tpl.id, idemKey: idemKey(userId, tpl.id, sha, sha2), inputKey: key, inputKey2: key2,
      consent: rt.consentWording ? [{ slot: 1, photoSha256: sha, wordingVersion: rt.consentWording }, ...(duo ? [{ slot: 2 as const, photoSha256: sha2!, wordingVersion: rt.consentWording }] : [])] : undefined });
  } catch (e) {
    await dropAll(rt, stored);                                                   // no job row -> no orphan photo
    throw e;
  }
  if (!res.created) await dropAll(rt, stored);                                   // duplicate: keep only the original upload(s)
  else if (rt.dispatcher) void rt.dispatcher.dispatch({ jobId: res.jobId, templateId: tpl.id, config: { faces: tpl.faces } });      // real-worker mode: background, never delays or fails the submission
  else await notifyQueued(rt, res.jobId);                                        // best effort, time-limited, id only: the database dispatcher works without it
  const row = await rt.store.getForUser(res.jobId, userId);
  if (!row) throw new ApiError("INTERNAL", "created job not readable");
  return { job: publicView(row), created: res.created };
}

async function dropAll(rt: Runtime, keys: string[]) {
  for (const k of keys) { try { await rt.storage.delete(k); } catch { /* the worker's janitor sweeps orphans */ } }
}

/** The public view plus, for a completed job under a retention period, when its video stops being available (finished_at + retention). Same rule the video link enforces. */
function withExpiry(rt: Runtime, row: JobRow): PublicJob {
  const view = publicView(row);
  if (row.state === "completed" && rt.videoRetentionSeconds && row.finished_at !== null) view.video_expires_at = row.finished_at + rt.videoRetentionSeconds;
  return view;
}

export async function jobStatus(rt: Runtime, userId: string, jobId: string): Promise<PublicJob> {
  if (!JOB_ID_RE.test(jobId)) throw new ApiError("NOT_FOUND", "bad job id");
  const row = await rt.store.getForUser(jobId, userId);
  if (!row) throw new ApiError("NOT_FOUND", "no such job for this user");           // another user's job looks exactly like a missing one
  return withExpiry(rt, row);
}

export async function listJobs(rt: Runtime, userId: string, limit: number, cursor: string | null) {
  const page = await rt.store.listForUser(userId, limit, cursor);
  return { jobs: page.rows.map((r) => withExpiry(rt, r)), next_cursor: page.nextCursor };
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

const STILL_RUNNING = "This video is still being created. Please try again when it has finished.";

/** The user's own job, or 404 (another user's job looks exactly like a missing one). */
async function ownJob(rt: Runtime, userId: string, jobId: string) {
  if (!JOB_ID_RE.test(jobId)) throw new ApiError("NOT_FOUND", "bad job id");
  const row = await rt.store.getForUser(jobId, userId);
  if (!row) throw new ApiError("NOT_FOUND", "no such job for this user");
  return row;
}

/** Removes the output object. The key is derived from the job id (validated, and the job is the caller's), never taken from a request. Idempotent: an object that is already gone is fine.
 *  Any storage failure is a 503: the caller must not report success, and nothing else has been changed yet. */
async function removeOutput(rt: Runtime, jobId: string) {
  try { await rt.storage.delete(`outputs/${jobId}.mp4`); }
  catch { throw new ApiError("SERVICE_UNAVAILABLE", "could not delete the output object"); }
}

/** DELETE /v1/jobs/{id}/video: deletes the finished video from storage and keeps the job in the history (state completed; the video link then answers 410 VIDEO_UNAVAILABLE, exactly as after the
 *  retention period). No database write, so it needs no extra database right. Repeating it is fine (204 again). Active job: 409. Failed job (no video ever existed): 409 like the video link. */
export async function deleteVideo(rt: Runtime, userId: string, jobId: string): Promise<void> {
  const row = await ownJob(rt, userId, jobId);
  if (row.state === "queued" || row.state === "processing") throw new ApiError("JOB_NOT_COMPLETED", row.state, 409, STILL_RUNNING);
  if (row.state === "failed") throw new ApiError("JOB_NOT_COMPLETED", row.state, 409, "This job failed; there is no video.");
  await removeOutput(rt, row.id);
}

/** DELETE /v1/jobs/{id}: deletes the video AND the job from the history. ORDER matters: the object first, the database row second. If the object cannot be deleted nothing else changes (503, the job is
 *  still listed, retry works). If the row cannot be deleted after the object is gone, 503 as well: the job stays listed with a video that answers 410, and a retry finishes the job (the object delete is
 *  idempotent). Success (204) is only reported when BOTH are done. A repeat after success is 404 (the job no longer exists). Photos are not touched here: the worker deletes them after the job and the
 *  bucket's `uploads/` lifecycle rule is the backstop. Reports about the job are kept for moderation. */
export async function deleteJob(rt: Runtime, userId: string, jobId: string): Promise<void> {
  const row = await ownJob(rt, userId, jobId);
  if (row.state === "queued" || row.state === "processing") throw new ApiError("JOB_NOT_COMPLETED", row.state, 409, STILL_RUNNING);
  if (row.state === "completed") await removeOutput(rt, row.id);
  try { await rt.store.deleteForUser(row.id, userId); }                          // false = a concurrent delete already removed it: the goal is reached
  catch (e) { throw e instanceof ApiError && e.code === "SERVICE_UNAVAILABLE" ? e : new ApiError("SERVICE_UNAVAILABLE", "could not delete the job"); }
}

const BULK_DELETE_MAX = 100;

/** DELETE /v1/jobs: "delete all my videos". Deletes every FINISHED job of the user (video object first, row second, exactly like deleteJob), at most 100 per call; `remaining: true` means call again.
 *  If ANY job is still queued or processing nothing is deleted (409): the worker owns it. A storage or database failure stops with 503 after the jobs already done (they stay deleted, the rest stay
 *  listed): repeating is safe. Reports are kept (moderation records). This removes the user's DATA only; the sign-in account itself belongs to the identity provider (not touched here). */
export async function deleteAllJobs(rt: Runtime, userId: string): Promise<{ deleted: number; remaining: boolean }> {
  const finished: JobRow[] = [];
  let cursor: string | null = null;
  do {
    const page = await rt.store.listForUser(userId, 50, cursor);
    for (const r of page.rows) {
      if (r.state === "queued" || r.state === "processing") throw new ApiError("JOB_NOT_COMPLETED", r.state, 409, STILL_RUNNING);
      finished.push(r);
    }
    cursor = page.nextCursor;
  } while (cursor);
  let deleted = 0;
  for (const r of finished.slice(0, BULK_DELETE_MAX)) {
    try { await deleteJob(rt, userId, r.id); deleted++; }
    catch (e) { if (e instanceof ApiError && e.code === "NOT_FOUND") continue; throw e; }          // already deleted by a concurrent call: the goal is reached
  }
  return { deleted, remaining: finished.length > BULK_DELETE_MAX };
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
