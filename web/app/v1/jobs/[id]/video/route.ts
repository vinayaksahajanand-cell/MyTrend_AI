import { json, preflight, route } from "../../../../../lib/http";
import { videoLink } from "../../../../../lib/service";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// A short-lived signed download link, only for the owner of a completed job.
export const GET = route(async ({ rt, userId, params }) => json(await videoLink(rt, userId, params.id)));
export const OPTIONS = preflight;
