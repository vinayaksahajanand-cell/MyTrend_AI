import { adminConfigFromEnv, requireAdmin } from "../../../../../lib/admin_templates";
import { removeDevice } from "../../../../../lib/admin_devices";
import { json, preflight, route } from "../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY: free a device slot (from another registered device; a device cannot remove itself).
export const DELETE = route(async ({ req, params }) => {
  const cfg = requireAdmin(req, adminConfigFromEnv());
  removeDevice(req, cfg.dir, params.id);
  return json({ removed: params.id });
}, { auth: false });
export const OPTIONS = preflight;
