import { ApiError } from "../../../lib/errors";
import { json, preflight, route } from "../../../lib/http";
import { CATEGORY_RE, TEMPLATE_SECTIONS, type TemplateSection } from "../../../lib/catalog";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// GET /v1/templates                      -> every active template with everything an app needs to show and use it: id, title, description, faces (1|2), type (solo|duo), category,
//                                           slot_labels (duo), duration, size, preview_url, section. Plus `categories`: [{id, count}] over the whole list (after `section`, before the other filters).
// GET /v1/templates?section=private|main  -> the Private (18+) tab, or everything except it
// GET /v1/templates?category=dance        -> one category        GET /v1/templates?faces=2 -> only two-person templates (filters combine)
export const GET = route(async ({ req, rt, partnerKey }) => {
  const q = new URL(req.url).searchParams;
  const section = q.get("section"), category = q.get("category"), faces = q.get("faces");
  if (section !== null && !(TEMPLATE_SECTIONS as readonly string[]).includes(section)) throw new ApiError("INVALID_REQUEST", "unknown section");
  if (category !== null && !CATEGORY_RE.test(category)) throw new ApiError("INVALID_REQUEST", "bad category");
  if (faces !== null && faces !== "1" && faces !== "2") throw new ApiError("INVALID_REQUEST", "faces must be 1 or 2");
  const all = rt.catalog.list((section as TemplateSection | null) ?? undefined, partnerKey);
  const counts = new Map<string, number>();
  for (const t of all) if (t.category) counts.set(t.category, (counts.get(t.category) ?? 0) + 1);
  const templates = all.filter((t) => (category === null || t.category === category) && (faces === null || t.faces === Number(faces)));
  return json({ templates, categories: [...counts].sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([id, count]) => ({ id, count })) });
}, { defaultEndUser: "_default" });        // read-only: a partner may browse with just its key
export const OPTIONS = preflight;
