// Template catalog READINESS review (a tool, not part of the API's request path). Reads a worker registry file and a catalog file and reports, per template, what is missing and what
// would block listing it. It never lists, activates or changes anything: listing a template stays an explicit owner decision (a template appears in the API only if the registry marks it
// active AND the catalog lists it, see catalog.ts). Findings:
//   blocker  = must be fixed before the template may be listed (or it must stay unlisted)
//   missing  = should be filled before launch (the API works without it, the app looks poor)
//   note     = a difference from the v1 product format, for the owner to decide
import { statSync } from "node:fs";
import path from "node:path";

export type Level = "blocker" | "missing" | "note";
export interface Finding { id: string; level: Level; field: string; message: string }

interface RegistryEntry { id: string; frames?: number; fps?: number; width?: number; height?: number; active?: boolean; faces?: number; sha256?: string; label_region?: unknown; note?: string; file?: string }
interface CatalogEntry { title?: string; description?: string; preview_url?: string | null; slot_labels?: unknown; listed?: boolean }

const PLACEHOLDER_SHA = /^(0+|1+|2+|3+|4+|5+|6+|7+|8+|9+|a+|f+)$/;
const RESTRICTED_NOTE = /third.?party|private technical test|technical testing only|not for (public|commercial)|never public/i;

export interface ReviewOptions { filesRoot?: string }      // when set, every template's video file must exist there (the folder the worker reads: worker/templates.py files_root)

export function reviewTemplates(registry: { _note?: string; templates?: RegistryEntry[] }, catalog: { templates?: Record<string, CatalogEntry> }, opts: ReviewOptions = {}): { findings: Finding[]; listed: string[]; registryOnly: string[] } {
  const findings: Finding[] = [];
  const listed: string[] = [], registryOnly: string[] = [];
  const f = (id: string, level: Level, field: string, message: string) => findings.push({ id, level, field, message });
  const fileNote = registry._note ?? "";
  for (const e of registry.templates ?? []) {
    const c = catalog.templates?.[e.id];
    const isListed = !!c && c.listed !== false;
    (isListed ? listed : registryOnly).push(e.id);
    if (!isListed) f(e.id, "blocker", "catalog", "no catalog entry: the template is NOT listed and the app cannot show or submit it (correct until the owner decides to list it)");
    if (e.active === false) f(e.id, "note", "active", "inactive in the registry: not exposed even if listed");
    const restricted = RESTRICTED_NOTE.exec(e.note ?? "") ?? RESTRICTED_NOTE.exec(fileNote);
    if (restricted) f(e.id, "blocker", "rights", `the registry marks this footage as restricted (it says "${restricted[0]}"): original or licensed templates only, so do not list it for users`);
    if (/^(example|mock)_/.test(e.id)) f(e.id, "blocker", "id", "an example/mock id: sample data, not a real template");
    if (typeof e.sha256 === "string" && PLACEHOLDER_SHA.test(e.sha256.replace(/\s/g, "").slice(0, 8)) && new Set(e.sha256).size <= 2) f(e.id, "blocker", "sha256", "placeholder hash: the worker verifies the real file against this hash");
    const faces = e.faces ?? 1;
    if (faces !== 1 && faces !== 2) f(e.id, "blocker", "faces", "faces must be 1 or 2");
    // the file: same path rule as the worker (relative, no ".."); with a files root, it must really be there and not empty
    if (e.file === undefined) { if (opts.filesRoot) f(e.id, "blocker", "file", "the registry entry has no video file"); }       // without a files root an absent field is left to the worker, which refuses it at load
    else if (typeof e.file !== "string" || !e.file || path.isAbsolute(e.file) || /^[A-Za-z]:/.test(e.file) || e.file.replace(/\\/g, "/").split("/").includes("..")) f(e.id, "blocker", "file", "the video file path is missing, absolute or contains ..: the worker refuses it");
    else if (opts.filesRoot) {
      try { if (statSync(path.resolve(opts.filesRoot, ...e.file.replace(/\\/g, "/").split("/"))).size <= 0) f(e.id, "blocker", "file", "the video file is empty"); }
      catch { f(e.id, "blocker", "file", "the video file is not in the templates folder: the worker could not render this template"); }
    }
    // output format against the v1 product spec: 9:16 MP4, 720p or 1080p, 30 fps, at most 10 s
    if (e.width && e.height) {
      const aspect = e.width / e.height;
      if (Math.abs(aspect - 9 / 16) > 0.01) f(e.id, "note", "format", `${e.width}x${e.height} is not 9:16 (v1 product format is 9:16)`);
      else if (!([720, 1080] as number[]).includes(e.width)) f(e.id, "note", "format", `${e.width}x${e.height}: v1 product sizes are 720x1280 and 1080x1920`);
    }
    if (e.fps && Math.abs(e.fps - 30) > 0.01) f(e.id, "note", "format", `${e.fps} fps (v1 product format is 30 fps)`);
    if (e.frames && e.fps && e.frames / e.fps > 10.0001) f(e.id, "blocker", "duration", `${(e.frames / e.fps).toFixed(1)} s is longer than the 10 s maximum`);
    if (!e.label_region) f(e.id, "note", "ai_label", "no baked AI label region: the label must then be added by the overlay finalizer (every output needs the visible AI label)");
    if (!c) continue;
    if (!c.title || !String(c.title).trim()) f(e.id, "blocker", "title", "missing title");
    if (!c.description) f(e.id, "missing", "description", "no description");
    if (c.preview_url == null) f(e.id, "missing", "preview_url", "no preview image/video (an https URL of an approved preview)");
    else if (!/^https:\/\//.test(c.preview_url)) f(e.id, "blocker", "preview_url", "preview_url must be https");
    if (faces === 2) {
      const sl = c.slot_labels;
      if (!Array.isArray(sl) || sl.length !== 2 || sl.some((s) => typeof s !== "string" || !s.trim()) || sl[0] === sl[1]) f(e.id, "blocker", "slot_labels", "a two-person template needs two different slot labels (who is person 1 = photo, person 2 = photo_2)");
    } else if (c.slot_labels !== undefined) f(e.id, "blocker", "slot_labels", "slot labels only belong to a two-person template");
  }
  for (const id of Object.keys(catalog.templates ?? {})) {
    if (!(registry.templates ?? []).some((t) => t.id === id)) f(id, "blocker", "registry", "listed in the catalog but missing from the registry: it can never be shown (the worker would not know it)");
  }
  return { findings, listed, registryOnly };
}

export function renderReport(r: ReturnType<typeof reviewTemplates>): string {
  const lines: string[] = [];
  const ids = [...new Set(r.findings.map((x) => x.id))];
  lines.push(`listed in the catalog: ${r.listed.length ? r.listed.join(", ") : "(none)"}   |   registry only (not listed): ${r.registryOnly.length ? r.registryOnly.join(", ") : "(none)"}`);
  for (const id of ids) {
    lines.push(`\n${id}`);
    for (const x of r.findings.filter((y) => y.id === id)) lines.push(`  [${x.level.toUpperCase().padEnd(7)}] ${x.field.padEnd(12)} ${x.message}`);
  }
  const n = (l: Level) => r.findings.filter((x) => x.level === l).length;
  lines.push(`\n${n("blocker")} blocker(s), ${n("missing")} missing, ${n("note")} note(s)`);
  return lines.join("\n");
}
