import { adminConfigFromEnv, requireAdmin, setRenderSettings } from "../../../../../../lib/admin_templates";
import { json, parseJsonObject, preflight, route } from "../../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY (POST, so the existing CORS preflight methods stay unchanged): the render settings of a staged template (mask, mask_blur, mask_padding, detector_score, enhancer). Applied at the next Publish.
export const POST = route(async ({ req, params }) => json({ template: await setRenderSettings(requireAdmin(req, adminConfigFromEnv()), params.id, await parseJsonObject(req)) }, 200, { "Cache-Control": "no-store" }), { auth: false });
export const OPTIONS = preflight;
