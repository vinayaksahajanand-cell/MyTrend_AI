import { adminConfigFromEnv, requireAdmin, setFaceSelection } from "../../../../../../lib/admin_templates";
import { json, parseJsonObject, preflight, route } from "../../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY (POST, so the existing CORS preflight methods stay unchanged): how a two-person staged template picks its faces ({"mode":"default"} | {"mode":"position"} | {"mode":"reference","reference_frame":n,"distance":d}). Applied at the next Publish.
export const POST = route(async ({ req, params }) => json({ template: await setFaceSelection(requireAdmin(req, adminConfigFromEnv()), params.id, await parseJsonObject(req)) }, 200, { "Cache-Control": "no-store" }), { auth: false });
export const OPTIONS = preflight;
