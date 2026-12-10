import { adminConfigFromEnv, readStagedVideo, requireAdmin } from "../../../../../../lib/admin_templates";
import { preflight, route } from "../../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// Owner-only: the staged source video, so the admin page can play it before Publish. A <video> tag cannot send the Authorization header, so the page fetches this as a blob.
export const GET = route(async ({ req, params }) => {
  const bytes = await readStagedVideo(requireAdmin(req, adminConfigFromEnv()), params.id);
  return new Response(new Uint8Array(bytes), { status: 200, headers: { "Content-Type": "video/mp4", "Content-Length": String(bytes.length), "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" } });
}, { auth: false });
export const OPTIONS = preflight;
