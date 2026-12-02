import { createReadStream, promises as fs } from "node:fs";
import { Readable } from "node:stream";
import { ApiError } from "../../../../lib/errors";
import { preflight, route } from "../../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// DEVELOPMENT / NO-GPU STAGING ONLY: serves a video for a signed token produced by the LOCAL storage driver (the token is the credential, so no bearer token here).
// With the S3/R2 driver this route answers 404 for everything: production downloads go straight to presigned object-storage links.
export const GET = route(async ({ req, rt, params }) => {
  if (!rt.localStorage) throw new ApiError("NOT_FOUND", "media route disabled", 404, "Not found.");
  const { file, filename } = await rt.localStorage.resolveToken(params.token);
  const size = (await fs.stat(file)).size;
  const range = /^bytes=(\d*)-(\d*)$/.exec(req.headers.get("range") ?? "");
  const headers: Record<string, string> = { "Content-Type": "video/mp4", "Content-Disposition": `attachment; filename="${filename}"`, "Accept-Ranges": "bytes", "Cache-Control": "private, no-store" };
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
