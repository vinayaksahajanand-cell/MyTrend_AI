import { ApiError } from "../../../../lib/errors";
import { json, preflight, route } from "../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export const GET = route(async ({ rt, params, partnerKey }) => {
  const t = rt.catalog.get(params.id, partnerKey);
  if (!t) throw new ApiError("UNKNOWN_TEMPLATE", "no such template");
  return json(t);
}, { defaultEndUser: "_default" });        // read-only: a partner may browse with just its key
export const OPTIONS = preflight;
