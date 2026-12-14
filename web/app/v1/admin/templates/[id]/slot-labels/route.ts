import { adminConfigFromEnv, requireAdmin, setSlotLabels } from "../../../../../../lib/admin_templates";
import { json, parseJsonObject, preflight, route } from "../../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY (POST): who each photo slot of a two-person staged template is, as the owner declares it ({"slot_labels":["Woman on the left","Man on the right"]}). Display text only; a live template's listing updates at once.
export const POST = route(async ({ req, params }) => json({ template: await setSlotLabels(requireAdmin(req, adminConfigFromEnv()), params.id, await parseJsonObject(req)) }, 200, { "Cache-Control": "no-store" }), { auth: false });
export const OPTIONS = preflight;
