import { adminConfigFromEnv, requireAdmin } from "../../../../../lib/admin_templates";
import { unpublishTemplate } from "../../../../../lib/admin_publish";
import { json, preflight, route } from "../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY "Remove from live" (lib/admin_publish.ts unpublishTemplate): takes one template out of the live registry and catalog. No video file is deleted. Answers 404 when the admin is not enabled.
export const DELETE = route(async ({ req, params }) => json({ removed: await unpublishTemplate(requireAdmin(req, adminConfigFromEnv()), params.id) }, 200, { "Cache-Control": "no-store" }), { auth: false });
export const OPTIONS = preflight;
