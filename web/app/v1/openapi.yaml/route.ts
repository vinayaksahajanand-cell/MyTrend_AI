import { docsEnabled, readSpec } from "../../../lib/docs";
import { ApiError } from "../../../lib/errors";
import { preflight, route } from "../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// The API contract (OpenAPI 3.1), public; the same file the developer package ships.
export const GET = route(async ({ rt }) => {
  const spec = docsEnabled(rt) ? readSpec() : null;
  if (spec === null) throw new ApiError("NOT_FOUND", "spec not available", 404, "No such route.");
  return new Response(spec, { headers: { "Content-Type": "application/yaml; charset=utf-8" } });
}, { auth: false });
export const OPTIONS = preflight;
