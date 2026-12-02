import { json, preflight, route } from "../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export const GET = route(async ({ rt }) => json({ templates: rt.catalog.list() }));
export const OPTIONS = preflight;
