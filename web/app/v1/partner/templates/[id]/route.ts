import { ApiError } from "../../../../../lib/errors";
import { deletePartnerTemplate, getPartnerTemplate, partnerTemplatesConfig } from "../../../../../lib/partner_templates";
import { json, preflight, route } from "../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const cfgOr404 = partnerTemplatesConfig;
export const GET = route(async ({ partnerKey, params }) => json({ template: await getPartnerTemplate(cfgOr404(), partnerKey!, params.id) }), { partnerOnly: true });
export const DELETE = route(async ({ partnerKey, params }) => { await deletePartnerTemplate(cfgOr404(), partnerKey!, params.id); return new Response(null, { status: 204 }); }, { partnerOnly: true });
export const OPTIONS = preflight;
