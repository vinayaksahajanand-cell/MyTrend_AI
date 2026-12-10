import { ApiError } from "../../../../lib/errors";
import { listPartnerTemplates, partnerTemplateSettings, partnerTemplatesConfig, submitPartnerTemplate } from "../../../../lib/partner_templates";
import { json, preflight, readBodyLimited, route } from "../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 600;                    // auto-approval encodes the AI label into the video

// PARTNER templates (lib/partner_templates.ts). Partner key only (a user token is refused). Answers 404 like an unknown path when the owner admin is not set up on this server.
const cfgOr404 = partnerTemplatesConfig;

export const GET = route(async ({ partnerKey }) => json({ templates: await listPartnerTemplates(cfgOr404(), partnerKey!) }), { partnerOnly: true });

export const POST = route(async ({ req, partnerKey }) => {
  const cfg = cfgOr404();
  const ct = req.headers.get("content-type") ?? "";
  if (!/^multipart\/form-data;\s*boundary=/i.test(ct)) throw new ApiError("INVALID_REQUEST", "not multipart/form-data", 415);
  const s = partnerTemplateSettings();
  const body = await readBodyLimited(req, s.maxBytes + 1024 * 1024);
  let fd: FormData;
  try { fd = await new Response(new Uint8Array(body), { headers: { "content-type": ct } }).formData(); } catch { throw new ApiError("INVALID_REQUEST", "unparseable multipart body"); }
  const template = await submitPartnerTemplate(cfg, partnerKey!, fd, { settings: s });
  return json({ template }, 201);
}, { partnerOnly: true });
export const OPTIONS = preflight;
