import { createReadStream, promises as fs } from "node:fs";
import { Readable } from "node:stream";
import { ApiError } from "../../../../../lib/errors";
import { preflight, route } from "../../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// PUBLIC template preview: the template's own (AI-labelled) video, so an app or the gallery can show it with a plain <video src>, which cannot send an Authorization header.
// Only LISTED, active, non-partner templates whose file exists under TEMPLATE_FILES_ROOT are served (anything else is the same 404). Read-only, GET only, byte ranges supported.
// Turn off with TEMPLATE_SELF_PREVIEW=0 (the catalog then lists no self-served preview_url, and this route still only serves listed templates).
export const GET = route(async ({ req, rt, params }) => {
  const notFound = () => new ApiError("NOT_FOUND", "no preview", 404, "No preview for this template.");
  if (!rt.catalog.get(params.id)) throw notFound();
  const file = rt.catalog.previewFile(params.id);
  if (!file) throw notFound();
  const size = (await fs.stat(file)).size;
  const headers: Record<string, string> = { "Content-Type": "video/mp4", "Content-Disposition": "inline", "Accept-Ranges": "bytes", "Cache-Control": "public, max-age=300" };
  const range = /^bytes=(\d*)-(\d*)$/.exec(req.headers.get("range") ?? "");
  let start = 0, end = size - 1, status = 200;
  if (range && (range[1] !== "" || range[2] !== "")) {
    start = range[1] === "" ? Math.max(0, size - Number(range[2])) : Number(range[1]);
    end = range[1] === "" || range[2] === "" ? size - 1 : Math.min(Number(range[2]), size - 1);
    if (!(start <= end) || start >= size) return new Response(null, { status: 416, headers: { ...headers, "Content-Range": `bytes */${size}` } });
    status = 206; headers["Content-Range"] = `bytes ${start}-${end}/${size}`;
  }
  headers["Content-Length"] = String(end - start + 1);
  return new Response(Readable.toWeb(createReadStream(file, { start, end })) as unknown as ReadableStream, { status, headers });
}, { auth: false });
export const OPTIONS = preflight;
