import { adminConfigFromEnv, requireAdmin, setSegments } from "../../../../../../lib/admin_templates";
import { json, parseJsonObject, preflight, route } from "../../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY (POST, so the existing CORS preflight methods stay unchanged): the PARTS of a staged template, each with its own face selection, mask and enhancer ({ parts: [] } removes them). Applied at the next Publish.
export const POST = route(async ({ req, params }) => json({ template: await setSegments(requireAdmin(req, adminConfigFromEnv()), params.id, await parseJsonObject(req)) }, 200, { "Cache-Control": "no-store" }), { auth: false });
export const OPTIONS = preflight;
