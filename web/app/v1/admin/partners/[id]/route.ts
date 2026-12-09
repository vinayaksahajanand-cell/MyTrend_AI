import { adminConfigFromEnv, requireAdmin } from "../../../../../lib/admin_templates";
import { partnerFileFromEnv, requirePartnerFile, revokePartner } from "../../../../../lib/admin_partners";
import { json, preflight, route } from "../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// DELETE = revoke (the record stays, status "revoked"; it stops working on the next request).
export const DELETE = route(async ({ req, params }) => {
  requireAdmin(req, adminConfigFromEnv());
  return json({ partner: await revokePartner(requirePartnerFile(partnerFileFromEnv()), params.id) });
}, { auth: false });
export const OPTIONS = preflight;
