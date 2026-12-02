import { DOCS_CSP, docsEnabled, docsHtml } from "../../../lib/docs";
import { ApiError } from "../../../lib/errors";
import { preflight, route } from "../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// Swagger UI for the real API (public; no authentication; switch off with API_DOCS=0).
export const GET = route(async ({ rt }) => {
  if (!docsEnabled(rt)) throw new ApiError("NOT_FOUND", "docs disabled", 404, "No such route.");
  return new Response(docsHtml(), { headers: { "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": DOCS_CSP } });
}, { auth: false });
export const OPTIONS = preflight;
