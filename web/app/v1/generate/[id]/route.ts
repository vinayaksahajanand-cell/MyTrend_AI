import { ApiError } from "../../../../lib/errors";
import { json, preflight, route } from "../../../../lib/http";
import { jobStatus, videoLink } from "../../../../lib/service";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// GET /v1/generate/{task_id}  (partner key only; X-API-Key or Bearer). Poll this until status is "completed" or "failed".
//   queued | processing -> { task_id, status, progress, message, template_id, created_at, finished_at }
//   completed            -> the same plus video_url (a short-lived download link, needs no key; ask again instead of storing it), video_url_expires_at and, when the server keeps videos for a limited time, video_available_until
//   failed               -> the same plus can_retry and error_category ("photo": ask for another photo; "service": try again later)
// A task is visible only to the key (and end user) that created it; anything else looks exactly like a missing task.
export const GET = route(async ({ rt, userId, params }) => {
  const job = await jobStatus(rt, userId, params.id);
  const out: Record<string, unknown> = { task_id: job.job_id, status: job.state, progress: job.progress, message: job.message, template_id: job.template_id, created_at: job.created_at, finished_at: job.finished_at };
  if (job.state === "completed") {
    try {
      const v = await videoLink(rt, userId, params.id);
      out.video_url = v.download_url; out.video_url_expires_at = v.expires_at;
    } catch (e) {
      if (!(e instanceof ApiError) || e.code !== "VIDEO_UNAVAILABLE") throw e;
      out.video_url = null; out.message = "This video is no longer available.";                  // finished, but past the retention period
    }
    if (job.video_expires_at !== undefined) out.video_available_until = job.video_expires_at;
  }
  if (job.state === "failed") { out.can_retry = job.can_retry ?? false; out.error_category = job.category ?? "service"; }
  return json(out);
}, { partnerOnly: true, defaultEndUser: "_default" });
export const OPTIONS = preflight;
