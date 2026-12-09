// DEVELOPMENT-ONLY preview of the template CANDIDATE catalogue (Session 3: .worktrees/template-catalogue/catalogue/catalogue.json) inside the localhost gallery.
// A Vite dev-server plugin: it runs only under `npm run dev` (apply: "serve") and is absent from `vite build`. It is READ-ONLY (it never writes anything), it adds NO route to the API, changes no
// OpenAPI contract, touches no worker registry, and it cannot make a candidate selectable: the gallery component renders candidates without any link into the create flow, and no candidate is in the
// API's registry. Only a whitelisted projection of each entry is served (no sourcing brief, no rights evidence or source text). Candidate preview files are served only if the catalogue names one
// AND it exists inside the repository (path containment); nothing is invented, so today every candidate shows "Preview pending".
import { createReadStream, existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import type { IncomingMessage, ServerResponse } from "node:http";
import path from "node:path";
import type { Plugin } from "vite";
import { mediaIndex } from "./devmedia.ts";

const root = path.resolve(import.meta.dirname);
// The catalogue plan is committed at catalogue/catalogue.json (a fresh clone has it); the old git-ignored worktree copy is only a fallback for the original developer's PC.
const IN_REPO_CATALOGUE = path.resolve(root, "..", "catalogue", "catalogue.json");
export const DEFAULT_CATALOGUE_FILE = existsSync(IN_REPO_CATALOGUE) ? IN_REPO_CATALOGUE : path.resolve(root, "..", ".worktrees", "template-catalogue", "catalogue", "catalogue.json");
const PREVIEW_TYPES: Record<string, string> = { ".mp4": "video/mp4", ".webm": "video/webm", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp" };

export interface CandidateView {
  id: string; title: string; description: string; category: string; faces: 1 | 2; slot_labels: string[] | null; tier: string; sort: number;
  rights_status: string; validation: { technical: string; faces: string; gpu: string }; release: { status: string; active: boolean };
  preview_url: string | null; preview_kind: "video" | "image" | null; target: { width: number; height: number; fps: number; max_duration_s: number } | null;
  /** "catalogue" = Session 3's catalogue.json; "proposed" = an extra candidate file in frontend/dev_catalogue/ that Session 3 has not merged yet. */
  origin: "catalogue" | "proposed" | "custom";
}
/** `proposed` = how many entries came from the extra files, `skipped` = malformed or duplicate-id entries and unreadable extra files (never silently dropped from the count shown to the owner). */
export interface CatalogueView { source: string; count: number; invalid: number; proposed: number; skipped: number; templates: CandidateView[] }

const s = (v: unknown, d = ""): string => (typeof v === "string" ? v : d);
const n = (v: unknown, d = 0): number => (typeof v === "number" && Number.isFinite(v) ? v : d);

/** Whitelisted projection of the parsed catalogue. `findPreview(entry)` returns a URL only when a real preview asset was found. Throws on a file that is not a catalogue. */
export function projectCatalogue(raw: unknown, sourceLabel: string, findPreview: (entry: any) => { url: string; kind: "video" | "image" } | null = () => null, origin: "catalogue" | "proposed" = "catalogue"): CatalogueView {
  const list = (raw as any)?.templates;
  if (!Array.isArray(list)) throw new Error("not a catalogue: no templates array");
  const out: CandidateView[] = []; let invalid = 0;
  list.forEach((e: any, i: number) => {
    if (!e || typeof e.id !== "string" || typeof e.title !== "string" || (e.faces !== 1 && e.faces !== 2)) { invalid++; return; }
    const t = e.target, pv = findPreview(e);
    out.push({
      id: e.id, title: e.title, description: s(e.description), category: s(e.category, "uncategorised"), faces: e.faces,
      slot_labels: Array.isArray(e.slot_labels) && e.slot_labels.every((x: unknown) => typeof x === "string") ? e.slot_labels : null,
      tier: s(e.tier, "unknown"), sort: n(e.sort, 1000 + i),
      rights_status: s(e.rights?.status, "needs_source"),
      validation: { technical: s(e.validation?.technical, "not_run"), faces: s(e.validation?.faces, "not_run"), gpu: s(e.validation?.gpu, "not_planned") },
      release: { status: s(e.release?.status, "candidate"), active: e.release?.active === true },
      preview_url: pv?.url ?? null, preview_kind: pv?.kind ?? null, origin,
      target: t && typeof t === "object" ? { width: n(t.width), height: n(t.height), fps: n(t.fps), max_duration_s: n(t.max_duration_s) } : null,
    });
  });
  out.sort((a, b) => a.sort - b.sort);
  return { source: sourceLabel, count: out.length, invalid, proposed: 0, skipped: 0, templates: out };
}

/** The main catalogue plus the entries of the extra ("proposed") files. An extra entry whose id already exists is skipped (the main catalogue always wins) and counted in `skipped`. */
export function mergeViews(main: CatalogueView, extras: CatalogueView[], unreadableExtras = 0): CatalogueView {
  const seen = new Set(main.templates.map((t) => t.id)); const added: CandidateView[] = []; let skipped = unreadableExtras;
  for (const x of extras) { skipped += x.invalid; for (const t of x.templates) { if (seen.has(t.id)) { skipped++; continue; } seen.add(t.id); added.push({ ...t, origin: "proposed" }); } }
  const templates = [...main.templates, ...added].sort((a, b) => a.sort - b.sort);
  return { ...main, count: templates.length, proposed: added.length, skipped, templates };
}

/** The local preview file named by an entry (`file.preview_file`), only when it exists and lies INSIDE one of the allowed roots; otherwise null. */
export function resolvePreview(entry: any, roots: string[]): string | null {
  const rel = entry?.file?.preview_file;
  if (typeof rel !== "string" || !rel || path.isAbsolute(rel)) return null;
  if (!PREVIEW_TYPES[path.extname(rel).toLowerCase()]) return null;
  for (const r of roots) {
    const base = path.resolve(r), p = path.resolve(base, rel);
    if (p !== base && p.startsWith(base + path.sep) && existsSync(p) && statSync(p).isFile()) return p;
  }
  return null;
}

function send(res: ServerResponse, status: number, body: unknown) {
  res.statusCode = status; res.setHeader("Content-Type", "application/json; charset=utf-8"); res.setHeader("Cache-Control", "no-store"); res.end(JSON.stringify(body));
}

const catalogueFile = () => process.env.MYTREND_CATALOGUE_FILE || DEFAULT_CATALOGUE_FILE;
const extraDir = () => process.env.MYTREND_CATALOGUE_EXTRA_DIR ?? path.join(root, "dev_catalogue");
const previewRoots = () => [path.resolve(path.dirname(catalogueFile()), ".."), root, path.resolve(root, "..")];
const relToRepo = (p: string) => path.relative(path.resolve(root, ".."), p).replace(/\\/g, "/");

/** The merged candidate list (Session 3's catalogue plus the extra "proposed" files), read-only. Also used by the dev admin plugin. */
export function loadCatalogueView(): { view: CatalogueView; byId: Map<string, string> } {
  const f = catalogueFile();
  const raw = JSON.parse(readFileSync(f, "utf8"));
  const byId = new Map<string, string>();
  const finder = (e: any) => {
    const p = resolvePreview(e, previewRoots()); if (!p) return null;
    byId.set(e.id, p); return { url: `/__dev/catalogue/preview/${encodeURIComponent(e.id)}`, kind: (PREVIEW_TYPES[path.extname(p).toLowerCase()].startsWith("video/") ? "video" : "image") as "video" | "image" };
  };
  const main = projectCatalogue(raw, relToRepo(f), finder, "catalogue");
  // Extra candidate files (not Session 3's): a broken one is counted and skipped, it never breaks the main catalogue.
  const extras: CatalogueView[] = []; let unreadable = 0; const dir = extraDir();
  if (existsSync(dir)) for (const name of readdirSync(dir).filter((n) => n.toLowerCase().endsWith(".json")).sort()) {
    try { extras.push(projectCatalogue(JSON.parse(readFileSync(path.join(dir, name), "utf8")), relToRepo(path.join(dir, name)), finder, "proposed")); } catch { unreadable++; }
  }
  return { view: mergeViews(main, extras, unreadable), byId };
}

/** Ids hidden by the dev admin's soft delete (out/dev_admin/state.json). Read-only; a missing or unreadable file means nothing is hidden. */
export function deletedIds(): Set<string> {
  try {
    const dir = process.env.MYTREND_ADMIN_DIR || path.join(path.resolve(root, ".."), "out", "dev_admin");
    const d = JSON.parse(readFileSync(path.join(dir, "state.json"), "utf8"))?.deleted;
    return new Set(Array.isArray(d) ? d.filter((x: unknown) => typeof x === "string") : []);
  } catch { return new Set(); }
}
/** Display names set by the dev admin (title overrides) (out/dev_admin/state.json `titles`). Read-only; missing or unreadable means none. */
export function titleOverrides(): Record<string, string> {
  try {
    const dir = process.env.MYTREND_ADMIN_DIR || path.join(path.resolve(root, ".."), "out", "dev_admin");
    const d = JSON.parse(readFileSync(path.join(dir, "state.json"), "utf8"))?.titles;
    return d && typeof d === "object" ? Object.fromEntries(Object.entries(d).filter(([, v]) => typeof v === "string" && v)) as Record<string, string> : {};
  } catch { return {}; }
}
export function hideDeleted(view: CatalogueView, gone: Set<string>): CatalogueView {
  if (!gone.size) return view;
  const templates = view.templates.filter((t) => !gone.has(t.id));
  return { ...view, count: templates.length, proposed: templates.filter((t) => t.origin === "proposed").length, templates };
}

export function devCatalogue(): Plugin {
  const file = catalogueFile, load = loadCatalogueView;
  return {
    name: "mytrend-dev-catalogue",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use((req: IncomingMessage, res: ServerResponse, next: () => void) => {
        const url = (req.url || "").split("?")[0];
        if (!url.startsWith("/__dev/catalogue")) return next();
        if (req.method !== "GET") return send(res, 405, { error: "GET only" });
        let loaded: ReturnType<typeof load>;
        try { loaded = load(); }
        catch (e: any) {
          const missing = e?.code === "ENOENT";
          return send(res, missing ? 404 : 500, { error: missing ? `Catalogue file not found (${path.relative(path.resolve(root, ".."), file()).replace(/\\/g, "/")}).` : `Catalogue file could not be read: ${String(e?.message || e).slice(0, 160)}` });
        }
        if (url === "/__dev/catalogue" || url === "/__dev/catalogue/") {
          const ti = titleOverrides(), view0 = hideDeleted(loaded.view, deletedIds()), view = { ...view0, templates: view0.templates.map((t) => (ti[t.id] ? { ...t, title: ti[t.id] } : t)) }, media = mediaIndex();     // a candidate with an uploaded video shows that video's poster
          return send(res, 200, { ...view, templates: view.templates.map((t) => (!t.preview_url && media.get(t.id)?.poster ? { ...t, preview_url: `/__dev/media/${encodeURIComponent(t.id)}/poster?v=${media.get(t.id)!.sha.slice(0, 12)}`, preview_kind: "image" as const } : t)) });
        }
        const m = /^\/__dev\/catalogue\/preview\/([^/]+)$/.exec(url);
        const p = m ? loaded.byId.get(decodeURIComponent(m[1])) : undefined;
        if (!p) return send(res, 404, { error: "No preview" });
        res.statusCode = 200; res.setHeader("Content-Type", PREVIEW_TYPES[path.extname(p).toLowerCase()]); res.setHeader("Cache-Control", "no-store");
        createReadStream(p).pipe(res);
      });
    },
  };
}
