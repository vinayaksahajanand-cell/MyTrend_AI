import { CATEGORY_RE } from "./catalog";
import { ApiError } from "./errors";
import { json, parseJobForm } from "./http";
import { submitJob } from "./service";
import type { route } from "./http";

type Ctx = Parameters<Parameters<typeof route>[0]>[0];

// Shared by POST /v1/generate (category in the form) and POST /v1/categories/{id}/generate (category in the path).
export async function startSimple({ req, rt, userId, partnerKey }: Ctx, pathCategory?: string) {
  const form = await parseJobForm(req, { aliases: { image: "photo", image_2: "photo_2" }, extraText: ["category"] });
  const category = pathCategory ?? (form.extra?.category || null);
  if (pathCategory && form.extra?.category && form.extra.category !== pathCategory) throw new ApiError("INVALID_REQUEST", "the category in the form differs from the one in the URL");
  if (form.templateId && category) throw new ApiError("INVALID_REQUEST", "send either template_id or category, not both");
  if (!form.templateId) {
    if (!category || !CATEGORY_RE.test(category)) throw new ApiError("INVALID_REQUEST", "send a category or a template_id");
    const faces = form.photo2 ? 2 : 1;
    const pick = rt.catalog.list(undefined, partnerKey).find((t) => t.category === category && t.faces === faces);
    if (!pick) throw new ApiError("UNKNOWN_TEMPLATE", `no ${faces}-person template in category ${category}`);
    form.templateId = pick.id;
  }
  const { job, created } = await submitJob(rt, userId, form, partnerKey);
  return json({ task_id: job.job_id, status: job.state, template_id: job.template_id, created }, created ? 202 : 200);
}
