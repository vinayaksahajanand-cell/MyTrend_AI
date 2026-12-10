import { adminConfigFromEnv, requireAdmin } from "../../../../lib/admin_templates";
import { listDevices } from "../../../../lib/admin_devices";
import { json, preflight, route } from "../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY: the devices registered for the owner login (never the device ids themselves, only a short hash prefix).
export const GET = route(async ({ req }) => {
  const cfg = requireAdmin(req, adminConfigFromEnv());
  return json({ max_devices: cfg.maxDevices ?? 0, devices: listDevices(req, cfg.dir) });
}, { auth: false });
export const OPTIONS = preflight;
