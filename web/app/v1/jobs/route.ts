import { ApiError } from "../../../lib/errors";
import { json, parseJobForm, preflight, route } from "../../../lib/http";
import { deleteAllJobs, listJobs, submitJob } from "../../../lib/service";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

// POST /v1/jobs: one-person AND two-person generation (the template's `faces` decides). 202 = created, 200 + created:false = identical live job returned.
export const POST = route(async ({ req, rt, userId, partnerKey }) => {
  const form = await parseJobForm(req);
  const { job, created } = await submitJob(rt, userId, form, partnerKey);
  return json({ job, created }, created ? 202 : 200);
});

// GET /v1/jobs: the signed-in user's history, newest first, cursor-paginated.
export const GET = route(async ({ req, rt, userId }) => {
  const u = new URL(req.url);
  const rawLimit = u.searchParams.get("limit");
  const limit = rawLimit === null ? 20 : Number(rawLimit);
  if (!Number.isInteger(limit) || limit < 1 || limit > 50) throw new ApiError("INVALID_REQUEST", "bad limit");
  const cursor = u.searchParams.get("cursor");
  if (cursor !== null && (cursor.length === 0 || cursor.length > 200)) throw new ApiError("INVALID_REQUEST", "bad cursor");
  return json(await listJobs(rt, userId, limit, cursor));
});

// DELETE /v1/jobs: delete ALL the user's finished videos and history entries (at most 100 per call; `remaining` says whether to call again). 409 while any job is still running; 503 on a storage or database failure (repeat).
export const DELETE = route(async ({ rt, userId }) => json(await deleteAllJobs(rt, userId)));
export const OPTIONS = preflight;
