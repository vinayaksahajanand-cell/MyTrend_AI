import { adminConfigFromEnv, getStaged, requireAdmin } from "../../../../../../lib/admin_templates";
import { publishTemplate } from "../../../../../../lib/admin_publish";
import { json, preflight, route } from "../../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 600;

// OWNER-ONLY one-click publish (lib/admin_publish.ts): bake the AI label, update the registry and catalog, upload to the bucket. Answers 404 when the admin is not enabled.
export const POST = route(async ({ req, params }) => {
  const cfg = requireAdmin(req, adminConfigFromEnv());
  const publish = await publishTemplate(cfg, params.id);
  return json({ template: await getStaged(cfg, params.id), publish });
}, { auth: false });
export const OPTIONS = preflight;
