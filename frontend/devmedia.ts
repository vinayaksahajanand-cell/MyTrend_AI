// DEVELOPMENT-ONLY media for the videos the owner uploaded through the dev admin (out/dev_admin/): a poster image and the video itself, so the localhost gallery can show a preview and play it.
// A Vite dev-server plugin (apply: "serve"): absent from `vite build`. It adds NO route to the API and changes no OpenAPI contract. GET/HEAD only, localhost only, and only for ids that the
// admin state lists with an uploaded file (and are not deleted); the file is found from the admin's own state (id + SHA-256), never from a client-supplied path. Byte ranges are supported so the video can seek.
import { createReadStream, existsSync, readFileSync, statSync } from "node:fs";
import type { IncomingMessage, ServerResponse } from "node:http";
import path from "node:path";
import type { Plugin } from "vite";

const root = path.resolve(import.meta.dirname);
export const defaultAdminDir = () => process.env.MYTREND_ADMIN_DIR || path.join(path.resolve(root, ".."), "out", "dev_admin");
const ID_RE = /^[a-z0-9_]+$/;
const SHA_RE = /^[0-9a-f]{64}$/;

export interface MediaEntry { id: string; sha: string; video: string; poster: string | null }

export function isLocalHost(host: string | undefined): boolean {
  if (!host) return false;
  const h = host.toLowerCase().replace(/:\d+$/, "");
  return h === "localhost" || h === "127.0.0.1" || h === "[::1]";
}

/** Uploaded, not deleted, file present on disk. The poster is optional (it is made by ffmpeg when the file is uploaded). Unreadable state = nothing. */
export function mediaIndex(dir: string = defaultAdminDir()): Map<string, MediaEntry> {
  const out = new Map<string, MediaEntry>();
  let s: any;
  try { s = JSON.parse(readFileSync(path.join(dir, "state.json"), "utf8")); } catch { return out; }
  const gone = new Set<string>(Array.isArray(s?.deleted) ? s.deleted : []);
  for (const [id, e] of Object.entries<any>(s?.entries ?? {})) {
    const sha = e?.upload?.sha256;
    if (!ID_RE.test(id) || gone.has(id) || typeof sha !== "string" || !SHA_RE.test(sha)) continue;
    const video = path.join(dir, "uploads", id, `${sha}.mp4`);
    if (!existsSync(video)) continue;
    const poster = path.join(dir, "previews", id, `${sha}.jpg`);
    out.set(id, { id, sha, video, poster: existsSync(poster) ? poster : null });
  }
  return out;
}

function send(res: ServerResponse, status: number, body: unknown) {
  res.statusCode = status; res.setHeader("Content-Type", "application/json; charset=utf-8"); res.setHeader("Cache-Control", "no-store"); res.end(JSON.stringify(body));
}

/** "bytes=a-b" | "bytes=a-" | "bytes=-n" against a file of `size` bytes; null = not satisfiable or malformed. */
export function parseRange(h: string, size: number): { start: number; end: number } | null {
  const m = /^bytes=(\d*)-(\d*)$/.exec(h.trim());
  if (!m || (m[1] === "" && m[2] === "") || size < 1) return null;
  let start: number, end: number;
  if (m[1] === "") { const n = Number(m[2]); if (n < 1) return null; start = Math.max(0, size - n); end = size - 1; }
  else { start = Number(m[1]); end = m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1); }
  return start <= end && start < size ? { start, end } : null;
}

export function createMediaHandler(getDir: () => string = defaultAdminDir) {
  return function handle(req: IncomingMessage, res: ServerResponse, next: () => void) {
    const url = (req.url || "").split("?")[0];
    if (!url.startsWith("/__dev/media")) return next();
    if (!isLocalHost(req.headers.host)) return send(res, 403, { error: "Media is available from localhost only." });
    if (req.method !== "GET" && req.method !== "HEAD") return send(res, 405, { error: "GET only" });
    const idx = mediaIndex(getDir());
    if (url === "/__dev/media/index") {
      const body: Record<string, { poster: boolean; video: boolean; v: string }> = {};
      for (const e of idx.values()) body[e.id] = { poster: !!e.poster, video: true, v: e.sha.slice(0, 12) };
      return send(res, 200, body);
    }
    const m = /^\/__dev\/media\/([a-z0-9_]+)\/(poster|video)$/.exec(url);
    const e = m ? idx.get(m[1]) : undefined;
    const file = e ? (m![2] === "poster" ? e.poster : e.video) : null;
    if (!file) return send(res, 404, { error: "No media" });
    const size = statSync(file).size;
    const type = m![2] === "poster" ? "image/jpeg" : "video/mp4";
    res.setHeader("Content-Type", type); res.setHeader("Accept-Ranges", "bytes"); res.setHeader("Cache-Control", "no-store");
    const range = req.headers.range;
    if (range && m![2] === "video") {
      const r = parseRange(range, size);
      if (!r) { res.statusCode = 416; res.setHeader("Content-Range", `bytes */${size}`); return res.end(); }
      res.statusCode = 206; res.setHeader("Content-Range", `bytes ${r.start}-${r.end}/${size}`); res.setHeader("Content-Length", String(r.end - r.start + 1));
      if (req.method === "HEAD") return res.end();
      return void createReadStream(file, { start: r.start, end: r.end }).pipe(res);
    }
    res.statusCode = 200; res.setHeader("Content-Length", String(size));
    if (req.method === "HEAD") return res.end();
    createReadStream(file).pipe(res);
  };
}

export function devMedia(): Plugin {
  return {
    name: "mytrend-dev-media",
    apply: "serve",
    configureServer(server) { server.middlewares.use(createMediaHandler()); },
  };
}
