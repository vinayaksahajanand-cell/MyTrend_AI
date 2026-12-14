import { ApiError } from "../../../../../../lib/errors";
import { adminConfigFromEnv, requireAdmin, setContact } from "../../../../../../lib/admin_templates";
import { MAX_CONTACT_BYTES, parseContactForm, parseContactRemove } from "../../../../../../lib/contact";
import { json, parseJsonObject, preflight, readBodyLimited, route } from "../../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// OWNER-ONLY (POST, so the existing CORS preflight methods stay unchanged): saves the CONTACT PROTECTION pack of one part (multipart: part, photo1, matte_a, matte_b) or removes it
// (JSON { "part": N, "remove": true }). Applied at the next Publish, and only when the server says the worker is new enough (ADMIN_WORKER_CONTACT=1). See lib/contact.ts.
export const POST = route(async ({ req, params }) => {
  const cfg = requireAdmin(req, adminConfigFromEnv());
  const ct = req.headers.get("content-type") ?? "";
  if (/^application\/json/i.test(ct)) return json({ template: await setContact(cfg, params.id, parseContactRemove(await parseJsonObject(req))) }, 200, { "Cache-Control": "no-store" });
  if (!/^multipart\/form-data;\s*boundary=/i.test(ct)) throw new ApiError("INVALID_REQUEST", "not multipart/form-data", 415);
  const body = await readBodyLimited(req, 2 * MAX_CONTACT_BYTES + 1024 * 1024);
  let fd: FormData;
  try { fd = await new Response(new Uint8Array(body), { headers: { "content-type": ct } }).formData(); } catch { throw new ApiError("INVALID_REQUEST", "unparseable multipart body"); }
  return json({ template: await setContact(cfg, params.id, await parseContactForm(fd)) }, 200, { "Cache-Control": "no-store" });
}, { auth: false });
export const OPTIONS = preflight;
