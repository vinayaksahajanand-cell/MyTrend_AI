import { ApiError } from "../../../../../lib/errors";
import { json, preflight, route } from "../../../../../lib/http";
import { CATEGORY_RE, TEMPLATE_SECTIONS, type TemplateSection } from "../../../../../lib/catalog";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// GET /v1/categories/{id}/templates               -> { category, templates: [...] }: the templates of one category, in the same shape as GET /v1/templates.
// GET /v1/categories/{id}/templates?faces=2       -> only two-person templates (1 = one-person)      ?section=private|main -> one tab only (filters combine)
// A malformed category id is 400 INVALID_REQUEST; a well-formed category nobody has gives an empty list (same as GET /v1/templates?category=...).
export const GET = route(async ({ req, rt, params, partnerKey }) => {
  const q = new URL(req.url).searchParams;
  const section = q.get("section"), faces = q.get("faces");
  if (!CATEGORY_RE.test(params.id)) throw new ApiError("INVALID_REQUEST", "bad category");
  if (section !== null && !(TEMPLATE_SECTIONS as readonly string[]).includes(section)) throw new ApiError("INVALID_REQUEST", "unknown section");
  if (faces !== null && faces !== "1" && faces !== "2") throw new ApiError("INVALID_REQUEST", "faces must be 1 or 2");
  const templates = rt.catalog.list((section as TemplateSection | null) ?? undefined, partnerKey).filter((t) => t.category === params.id && (faces === null || t.faces === Number(faces)));
  return json({ category: params.id, templates });
}, { defaultEndUser: "_default" });        // read-only: a partner may browse with just its key
export const OPTIONS = preflight;
