import { ApiError } from "../../../../lib/errors";
import { ADMIN_MAX_BYTES, adminConfigFromEnv, listStaged, parseNewTemplate, requireAdmin, stageTemplate } from "../../../../lib/admin_templates";
import { json, preflight, readBodyLimited, route } from "../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY (lib/admin_templates.ts). Not the user-JWT route: auth is done inside with the separate owner token, and the route answers 404 when the admin is not enabled.
export const GET = route(async ({ req }) => json({ templates: await listStaged(requireAdmin(req, adminConfigFromEnv())) }), { auth: false });

export const POST = route(async ({ req }) => {
  const cfg = requireAdmin(req, adminConfigFromEnv());
  const ct = req.headers.get("content-type") ?? "";
  if (!/^multipart\/form-data;\s*boundary=/i.test(ct)) throw new ApiError("INVALID_REQUEST", "not multipart/form-data", 415);
  const body = await readBodyLimited(req, ADMIN_MAX_BYTES + 1024 * 1024);
  let fd: FormData;
  try { fd = await new Response(new Uint8Array(body), { headers: { "content-type": ct } }).formData(); } catch { throw new ApiError("INVALID_REQUEST", "unparseable multipart body"); }
  return json({ template: await stageTemplate(cfg, await parseNewTemplate(fd)) }, 201);
}, { auth: false });

export const OPTIONS = preflight;
