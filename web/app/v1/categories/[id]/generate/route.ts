import { preflight, route } from "../../../../../lib/http";
import { startSimple } from "../../../../../lib/simple_generate";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

// POST /v1/categories/{category}/generate   (partner key only: X-API-Key)   multipart/form-data: image, [image_2], age_confirmed, rights_confirmed, [age_confirmed_2, rights_confirmed_2]
// The same as POST /v1/generate with category={category}, but the category is in the URL. A one-photo call picks the first one-person template of the category, a two-photo call the first two-person one.
// -> 202 { task_id, status, template_id, created }; poll GET /v1/generate/{task_id} for the status and the finished video_url.
export const POST = route((ctx) => startSimple(ctx, ctx.params.id), { partnerOnly: true, defaultEndUser: "_default" });
export const OPTIONS = preflight;
