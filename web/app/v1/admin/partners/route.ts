import { adminConfigFromEnv, requireAdmin } from "../../../../lib/admin_templates";
import { createPartner, listPartners, partnerFileFromEnv, requirePartnerFile } from "../../../../lib/admin_partners";
import { json, parseJsonObject, preflight, route } from "../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY partner API keys ("API users"). Auth is the owner token (same as /v1/admin/templates).
const gate = (req: Request) => { requireAdmin(req, adminConfigFromEnv()); return requirePartnerFile(partnerFileFromEnv()); };
export const GET = route(async ({ req }) => json({ partners: await listPartners(gate(req)) }), { auth: false });
export const POST = route(async ({ req }) => {
  const file = gate(req);
  const { key, partner } = await createPartner(file, await parseJsonObject(req));
  return json({ partner, key, note: "Copy the key now: it is not stored and cannot be shown again." }, 201, { "Cache-Control": "no-store" });
}, { auth: false });
export const OPTIONS = preflight;
