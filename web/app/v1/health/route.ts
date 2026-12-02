import { json, preflight, route } from "../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// Liveness + database reachability. No authentication, and no internal detail in the answer.
export const GET = route(async ({ rt }) => ((await rt.store.ping()) ? json({ status: "ok" }) : json({ status: "unavailable" }, 503)), { auth: false });
export const OPTIONS = preflight;
