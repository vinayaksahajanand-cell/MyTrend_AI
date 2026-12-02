import { json, parseJsonObject, preflight, route } from "../../../../../lib/http";
import { reportJob } from "../../../../../lib/service";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// POST /v1/jobs/{id}/report: the in-app report button. 202 {status: "received"}; only for the signed-in user's own job.
export const POST = route(async ({ req, rt, userId, params }) => json(await reportJob(rt, userId, params.id, await parseJsonObject(req)), 202));
export const OPTIONS = preflight;
