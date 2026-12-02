import { json, preflight, route } from "../../../../lib/http";
import { jobStatus } from "../../../../lib/service";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export const GET = route(async ({ rt, userId, params }) => json(await jobStatus(rt, userId, params.id)));
export const OPTIONS = preflight;
