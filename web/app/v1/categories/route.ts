import { ApiError } from "../../../lib/errors";
import { json, preflight, route } from "../../../lib/http";
import { TEMPLATE_SECTIONS, type TemplateSection } from "../../../lib/catalog";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// GET /v1/categories                      -> { categories: [{ id, count }] }: every category that has at least one template this caller can see, with its template count.
// GET /v1/categories?section=private|main -> the same, for the Private (18+) tab or for everything else.
// Path-style companion of GET /v1/templates?category=...; the templates of one category are at GET /v1/categories/{id}/templates.
export const GET = route(async ({ req, rt, partnerKey }) => {
  const section = new URL(req.url).searchParams.get("section");
  if (section !== null && !(TEMPLATE_SECTIONS as readonly string[]).includes(section)) throw new ApiError("INVALID_REQUEST", "unknown section");
  const counts = new Map<string, number>();
  for (const t of rt.catalog.list((section as TemplateSection | null) ?? undefined, partnerKey)) if (t.category) counts.set(t.category, (counts.get(t.category) ?? 0) + 1);
  return json({ categories: [...counts].sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([id, count]) => ({ id, count })) });
}, { defaultEndUser: "_default" });        // read-only: a partner may browse with just its key
export const OPTIONS = preflight;
