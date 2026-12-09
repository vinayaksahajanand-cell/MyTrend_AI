import { ApiError } from "../../../lib/errors";
import { json, preflight, route } from "../../../lib/http";
import { TEMPLATE_SECTIONS, type TemplateSection } from "../../../lib/catalog";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// GET /v1/templates                    -> every active template (each carries `section`)
// GET /v1/templates?section=private    -> only the Private (18+) tab: romance and kissing templates
// GET /v1/templates?section=main       -> everything except the Private tab
export const GET = route(async ({ req, rt }) => {
  const raw = new URL(req.url).searchParams.get("section");
  if (raw !== null && !(TEMPLATE_SECTIONS as readonly string[]).includes(raw)) throw new ApiError("INVALID_REQUEST", "unknown section");
  return json({ templates: rt.catalog.list((raw as TemplateSection | null) ?? undefined) });
});
export const OPTIONS = preflight;
