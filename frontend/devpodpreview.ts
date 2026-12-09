// DEVELOPMENT-ONLY read-only preview feed for a coworker who reaches the Vite dev server through the tunnel. `apply: "serve"`: absent from `vite build`.
// It answers the SAME URLs the gallery already uses (/__dev/media/index, /__dev/media/<id>/poster|video) but ONLY for REMOTE requests, and ONLY for the templates the
// Pod set lists in out/pod_admin/api_registry.json (the 12 templates the Pod can render). Files come from out/pod_admin/templates (the labelled video) and
// out/pod_admin/previews (a poster). The id is matched against the registry, never used as a path. GET/HEAD only, byte ranges for seeking. Requests from this PC
// are untouched: they keep using devmedia.ts. It adds no API route and changes no OpenAPI contract.
import { createReadStream, existsSync, readFileSync, statSync } from "node:fs";
import type { IncomingMessage, ServerResponse } from "node:http";
import path from "node:path";
import type { Plugin } from "vite";
import { isRemote } from "./devtunnel.ts";
import { parseRange } from "./devmedia.ts";

const root = path.resolve(import.meta.dirname);
export const defaultPodDir = () => process.env.MYTREND_POD_PREVIEW_DIR || path.join(path.resolve(root, ".."), "out", "pod_admin");
const ID_RE = /^[a-z0-9_]+$/;
const FILE_RE = /^[A-Za-z0-9_.-]+\.mp4$/;

export interface PodPreview { id: string; video: string; poster: string | null; v: string }

/** Registry entries with a readable video file. Unreadable registry = nothing. */
export function podPreviewIndex(dir: string = defaultPodDir()): Map<string, PodPreview> {
  const out = new Map<string, PodPreview>();
  let reg: any;
  try { reg = JSON.parse(readFileSync(path.join(dir, "api_registry.json"), "utf8")); } catch { return out; }
  for (const t of Array.isArray(reg?.templates) ? reg.templates : []) {
    if (!t || t.active === false || typeof t.id !== "string" || typeof t.file !== "string" || !ID_RE.test(t.id) || !FILE_RE.test(t.file)) continue;
    const video = path.join(dir, "templates", t.file);
    if (!existsSync(video)) continue;
    const poster = path.join(dir, "previews", `${t.id}.jpg`);
    out.set(t.id, { id: t.id, video, poster: existsSync(poster) ? poster : null, v: String(t.sha256 ?? "").slice(0, 12) });
  }
  return out;
}

function send(res: ServerResponse, status: number, body: unknown) {
  res.statusCode = status; res.setHeader("Content-Type", "application/json; charset=utf-8"); res.setHeader("Cache-Control", "no-store"); res.end(JSON.stringify(body));
}

export function createPodPreviewHandler(getDir: () => string = defaultPodDir) {
  return function handle(req: IncomingMessage, res: ServerResponse, next: () => void) {
    const url = (req.url || "").split("?")[0];
    if (!url.startsWith("/__dev/media")) return next();
    if (!isRemote(req.headers)) return next();
    if (req.method !== "GET" && req.method !== "HEAD") return send(res, 405, { error: "GET only" });
    const idx = podPreviewIndex(getDir());
    if (url === "/__dev/media/index") {
      const body: Record<string, { poster: boolean; video: boolean; v: string }> = {};
      for (const e of idx.values()) body[e.id] = { poster: !!e.poster, video: true, v: e.v };
      return send(res, 200, body);
    }
    const m = /^\/__dev\/media\/([a-z0-9_]+)\/(poster|video)$/.exec(url);
    const e = m ? idx.get(m[1]) : undefined;
    const file = e ? (m![2] === "poster" ? e.poster : e.video) : null;
    if (!file) return send(res, 404, { error: "No media" });
    const size = statSync(file).size;
    res.setHeader("Content-Type", m![2] === "poster" ? "image/jpeg" : "video/mp4"); res.setHeader("Accept-Ranges", "bytes"); res.setHeader("Cache-Control", "no-store");
    const range = req.headers.range;
    if (range && m![2] === "video") {
      const r = parseRange(range, size);
      if (!r) { res.statusCode = 416; res.setHeader("Content-Range", `bytes */${size}`); return void res.end(); }
      res.statusCode = 206; res.setHeader("Content-Range", `bytes ${r.start}-${r.end}/${size}`); res.setHeader("Content-Length", String(r.end - r.start + 1));
      if (req.method === "HEAD") return void res.end();
      return void createReadStream(file, { start: r.start, end: r.end }).pipe(res);
    }
    res.statusCode = 200; res.setHeader("Content-Length", String(size));
    if (req.method === "HEAD") return void res.end();
    createReadStream(file).pipe(res);
  };
}

export function devPodPreview(): Plugin {
  return {
    name: "mytrend-dev-pod-preview",
    apply: "serve",
    configureServer(server) { server.middlewares.use(createPodPreviewHandler()); },
  };
}
