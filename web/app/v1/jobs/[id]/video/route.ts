import { json, preflight, route } from "../../../../../lib/http";
import { deleteVideo, videoLink } from "../../../../../lib/service";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// A short-lived signed download link, only for the owner of a completed job.
export const GET = route(async ({ rt, userId, params }) => json(await videoLink(rt, userId, params.id)));
// Deletes only the video file; the job stays in the history (its video link then answers 410). Idempotent (204).
export const DELETE = route(async ({ rt, userId, params }) => { await deleteVideo(rt, userId, params.id); return new Response(null, { status: 204 }); });
export const OPTIONS = preflight;
