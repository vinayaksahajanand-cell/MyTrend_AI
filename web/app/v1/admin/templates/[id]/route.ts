import { adminConfigFromEnv, deleteStaged, getStaged, requireAdmin } from "../../../../../lib/admin_templates";
import { json, preflight, route } from "../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export const GET = route(async ({ req, params }) => json({ template: await getStaged(requireAdmin(req, adminConfigFromEnv()), params.id) }), { auth: false });
export const DELETE = route(async ({ req, params }) => { await deleteStaged(requireAdmin(req, adminConfigFromEnv()), params.id); return new Response(null, { status: 204 }); }, { auth: false });
export const OPTIONS = preflight;
