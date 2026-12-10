import { adminConfigFromEnv, requireAdmin } from "../../../../../../lib/admin_templates";
import { rejectPartnerTemplate } from "../../../../../../lib/partner_templates";
import { json, parseJsonObject, preflight, route } from "../../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY: reject a pending PARTNER template with a reason, JSON {"reason": "..."}. (Approving is the normal Publish.) 404 when the admin is not enabled.
export const POST = route(async ({ req, params }) => {
  const cfg = requireAdmin(req, adminConfigFromEnv());
  const body = req.headers.get("content-type") ? await parseJsonObject(req) : {};
  return json({ template: await rejectPartnerTemplate(cfg, params.id, body.reason) });
}, { auth: false });
export const OPTIONS = preflight;
