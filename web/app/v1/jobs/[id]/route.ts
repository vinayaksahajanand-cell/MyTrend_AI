import { json, preflight, route } from "../../../../lib/http";
import { deleteJob, jobStatus } from "../../../../lib/service";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export const GET = route(async ({ rt, userId, params }) => json(await jobStatus(rt, userId, params.id)));
// Deletes the finished job and its video (204). Only the owner; active job 409; storage or database failure 503 (never a false success).
export const DELETE = route(async ({ rt, userId, params }) => { await deleteJob(rt, userId, params.id); return new Response(null, { status: 204 }); });
export const OPTIONS = preflight;
