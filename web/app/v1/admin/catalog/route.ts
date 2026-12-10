import { ApiError } from "../../../../lib/errors";
import { adminConfigFromEnv, requireAdmin } from "../../../../lib/admin_templates";
import { TEMPLATE_SECTIONS, type TemplateSection } from "../../../../lib/catalog";
import { json, preflight, route } from "../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY, read-only: the PUBLISHED templates this API serves right now (the same list a partner gets from GET /v1/templates), for checking what is live.
// ?section=private|main filters like the public route; no parameter = all. `withheld` lists ids the production review keeps out of the public list, with the reasons.
// Auth is the separate owner token (lib/admin_templates.ts); the route answers 404 when the admin is not enabled.
export const GET = route(async ({ req, rt }) => {
  requireAdmin(req, adminConfigFromEnv());
  const raw = new URL(req.url).searchParams.get("section");
  if (raw !== null && !(TEMPLATE_SECTIONS as readonly string[]).includes(raw)) throw new ApiError("INVALID_REQUEST", "section must be private or main");
  const section = (raw ?? undefined) as TemplateSection | undefined;
  return json({ templates: rt.catalog.list(section), withheld: section === "main" ? [] : rt.catalog.excluded.filter((e) => section === undefined || e.id.startsWith("rk_")) });
}, { auth: false });

export const OPTIONS = preflight;
