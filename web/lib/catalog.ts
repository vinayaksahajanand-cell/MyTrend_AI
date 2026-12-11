// Template catalog. FACTS (faces, size, duration, active) come from the worker's own registry file (the same JSON the GPU worker loads: worker/templates.py), so the API can never
// disagree with the worker about whether a template is one-person or two-person. DISPLAY data (title, preview, slot labels, order) comes from a separate catalog file, because the
// registry deliberately has no such fields. A template is exposed and accepted ONLY if it is active in the registry AND listed in the catalog: registry-only (test, third-party,
// unreleased) templates stay invisible and cannot be submitted. Fails closed on any inconsistency (a two-person template without two slot labels, a bad id, a duplicate).
import { existsSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { reviewTemplates } from "./catalog_review";

const ID_RE = /^[a-z0-9_]{1,40}$/;                // same rule as worker/templates.py ID_RE

export interface PublicTemplate {
  id: string;
  title: string;
  description?: string;
  faces: 1 | 2;
  type: TemplateType;                             // "solo" (one person, one photo) or "duo" (two people, two photos): the same fact as `faces`, in words
  category: string | null;                       // e.g. dance, trending, movie_scene; a machine value the app maps to a label. null when the catalog entry has none
  duration_s: number;
  width: number;
  height: number;
  preview_url: string | null;
  slot_labels?: [string, string];                 // two-person only: who is "person 1" and "person 2" (the order of photo and photo_2)
  section: TemplateSection;                       // "private" = the app's Private (18+) tab; "main" = everything else. Display grouping only: consent rules are identical.
  private_category?: PrivateCategory;             // only when section is "private"
}
export type TemplateSection = "main" | "private";
export type TemplateType = "solo" | "duo";
export const CATEGORY_RE = /^[a-z0-9_]{1,40}$/;
export type PrivateCategory = "romance" | "kissing";
export const TEMPLATE_SECTIONS: readonly TemplateSection[] = ["main", "private"];
/** Same rule as frontend/src/private.ts: ids with the rk_ prefix are the Private (romance / kissing) templates; an id containing "kiss" is Kissing, the rest Romance. */
export const isPrivateId = (id: string): boolean => id.startsWith("rk_");
export const privateCategoryOf = (id: string): PrivateCategory => (/kiss/i.test(id) ? "kissing" : "romance");

interface RegistryEntry { id: string; frames: number; fps: number; width: number; height: number; active?: boolean; faces?: number }
interface CatalogEntry { title: string; description?: string; preview_url?: string | null; slot_labels?: unknown; sort?: number; listed?: boolean; partner?: string; category?: unknown }

export const PARTNER_ID_RE = /^[a-f0-9]{8}$/;
/** The id of a template a partner registered: `pt_<partner key id>_<slug>`. Fits the 40-character template id rule (3 + 8 + 1 + at most 28). */
export const partnerTemplateId = (keyId: string, slug: string): string => `pt_${keyId}_${slug}`;

/** strict = the production rule: a LISTED template that fails the readiness review (restricted/third-party footage, placeholder hash, example/mock id, longer than 15 s, bad or - with
 * filesRoot - missing video file) is EXCLUDED: not listed, not accepted for a job. The rest of the catalog keeps working; the exclusion is logged (ids and reasons only) and visible in `excluded`. */
export interface CatalogOptions {
  strict?: boolean; filesRoot?: string;
  /** When set (a URL prefix, "" = a path relative to the API), a listed template WITHOUT its own preview_url gets `<prefix>/v1/templates/<id>/preview` as long as its video file exists under filesRoot.
   *  The API then serves the preview itself (GET /v1/templates/{id}/preview), so no CDN or https bucket is needed. An explicit https preview_url in the catalog always wins. */
  selfPreviewBase?: string;
}

export class Catalog {
  private items = new Map<string, PublicTemplate>();
  /** template id -> the registry's relative video file (used only for the self-served preview). */
  private files = new Map<string, string>();
  /** template id -> partner key id, for templates a partner registered. Such a template is visible and usable ONLY for that partner key (never for another partner or a normal user). */
  private owners = new Map<string, string>();
  private stamp = "";
  private logged = "";
  /** Templates that are listed in the catalog but withheld by the strict review (diagnostics for operators and tests; never sent to a client). */
  excluded: { id: string; reasons: string[] }[] = [];
  constructor(private readonly registryPath: string, private readonly catalogPath: string, private readonly opts: CatalogOptions = {}) { this.reload(true); }

  private fileStamp(): string {
    return `${statSync(this.registryPath).mtimeMs}:${statSync(this.catalogPath).mtimeMs}`;
  }

  /** Re-reads both files when either changed (cheap stat per request), so a catalog update needs no restart. A broken new file keeps the last good catalog. */
  private reload(first = false) {
    let stamp: string;
    try { stamp = this.fileStamp(); } catch (e) { if (first) throw e; return; }
    if (!first && stamp === this.stamp) return;
    try {
      const registry = JSON.parse(readFileSync(this.registryPath, "utf8")), catalog = JSON.parse(readFileSync(this.catalogPath, "utf8"));
      const items = build(registry, catalog);
      const excluded: { id: string; reasons: string[] }[] = [];
      if (this.opts.strict) {
        const review = reviewTemplates(registry, catalog, { filesRoot: this.opts.filesRoot });
        for (const id of review.listed) {
          const blockers = review.findings.filter((x) => x.id === id && x.level === "blocker" && x.field !== "catalog").map((x) => `${x.field}: ${x.message}`);
          if (blockers.length && items.delete(id)) excluded.push({ id, reasons: blockers });
        }
      }
      const files = new Map<string, string>();
      for (const e of (registry.templates ?? []) as { id: string; file?: unknown }[]) if (typeof e.file === "string") files.set(e.id, e.file);
      const owners = partnerOwners(catalog, items);
      if (this.opts.selfPreviewBase !== undefined) {
        for (const t of items.values()) if (t.preview_url == null && resolveVideo(this.opts.filesRoot, files, owners, t.id)) t.preview_url = `${this.opts.selfPreviewBase.replace(/\/+$/, "")}/v1/templates/${t.id}/preview`;
      }
      this.files = files;
      this.items = items;
      this.owners = owners;
      this.excluded = excluded;
      const sig = JSON.stringify(excluded);
      if (sig !== this.logged) { this.logged = sig; for (const x of excluded) console.warn(`catalog_excluded id=${x.id} reasons=${x.reasons.map((r) => r.split(":")[0]).join(",")}`); }       // field names only in the log
      this.stamp = stamp;
    } catch (e) {
      if (first) throw e;                          // at start-up: refuse to run with a bad catalog; later: keep serving the last good one
    }
  }

  /** Absolute path of a LISTED template's video for the public preview route, or null (unknown or unlisted id, partner-owned template, no filesRoot, unsafe path, missing file). */
  previewFile(id: string): string | null { this.reload(); return this.items.has(id) ? resolveVideo(this.opts.filesRoot, this.files, this.owners, id) : null; }

  /** `partnerKey` = the partner key id of the caller (null/undefined for a normal user). A partner's own template is shown only to that key; everyone else gets the same answer as for an unknown id. */
  /** Set by the request layer: the categories a partner key is limited to (null = all). A limited key sees, and can start, only templates of those categories (plus its own templates). */
  scopeOf: (keyId: string) => string[] | null = () => null;
  private visible(id: string, partnerKey?: string | null): boolean {
    const o = this.owners.get(id);
    if (o !== undefined) return o === partnerKey;
    if (!partnerKey) return true;
    const scope = this.scopeOf(partnerKey);
    if (!scope) return true;
    const c = this.items.get(id)?.category;
    return !!c && scope.includes(c);
  }
  list(section?: TemplateSection, partnerKey?: string | null): PublicTemplate[] { this.reload(); const all = [...this.items.values()].filter((t) => this.visible(t.id, partnerKey)); return section ? all.filter((t) => t.section === section) : all; }
  get(id: string, partnerKey?: string | null): PublicTemplate | null { this.reload(); return typeof id === "string" && this.visible(id, partnerKey) ? this.items.get(id) ?? null : null; }
}

function resolveVideo(root: string | undefined, files: Map<string, string>, owners: Map<string, string>, id: string): string | null {
  const rel = typeof id === "string" ? files.get(id) : undefined;
  if (!root || !rel || !ID_RE.test(id) || owners.has(id)) return null;
  const base = path.resolve(root), abs = path.resolve(base, rel);
  if (!abs.startsWith(base + path.sep)) return null;                 // never outside the template folder
  return existsSync(abs) ? abs : null;
}

/** Reads the `partner` field of the catalog entries. Fails closed: a bad partner id, or an id that does not carry its owner's prefix, refuses the whole catalog (the previous good one keeps serving). */
function partnerOwners(catalog: { templates?: Record<string, CatalogEntry> }, items: Map<string, PublicTemplate>): Map<string, string> {
  const out = new Map<string, string>();
  for (const [id, c] of Object.entries(catalog.templates ?? {})) {
    if (c.partner === undefined) continue;
    if (typeof c.partner !== "string" || !PARTNER_ID_RE.test(c.partner) || !id.startsWith(`pt_${c.partner}_`)) throw new Error(`catalog: bad partner owner for ${id}`);
    if (items.has(id)) out.set(id, c.partner);
  }
  return out;
}

export function build(registry: { templates?: RegistryEntry[] }, catalog: { templates?: Record<string, CatalogEntry> }): Map<string, PublicTemplate> {
  const out: { t: PublicTemplate; sort: number }[] = [];
  const seen = new Set<string>();
  for (const e of registry.templates ?? []) {
    if (!ID_RE.test(e.id)) throw new Error(`catalog: invalid template id ${JSON.stringify(e.id)}`);
    if (seen.has(e.id)) throw new Error(`catalog: duplicate template id ${e.id}`);
    seen.add(e.id);
    const c = catalog.templates?.[e.id];
    if (!c || c.listed === false || e.active === false) continue;        // not exposed
    const faces = e.faces ?? 1;
    if (faces !== 1 && faces !== 2) throw new Error(`catalog: faces must be 1 or 2 (${e.id})`);
    if (!(e.fps > 0) || !(e.frames >= 1) || !(e.width >= 1) || !(e.height >= 1)) throw new Error(`catalog: bad numbers in the registry entry ${e.id}`);
    if (typeof c.title !== "string" || !c.title.trim() || c.title.length > 80) throw new Error(`catalog: title missing or too long (${e.id})`);
    if (c.category !== undefined && c.category !== null && (typeof c.category !== "string" || !CATEGORY_RE.test(c.category))) throw new Error(`catalog: category must be lowercase letters, digits and _ (${e.id})`);
    const t: PublicTemplate = { id: e.id, title: c.title, faces, type: faces === 2 ? "duo" : "solo", category: (c.category as string | null | undefined) ?? null, duration_s: Math.round((e.frames / e.fps) * 100) / 100, width: e.width, height: e.height, preview_url: c.preview_url ?? null, section: isPrivateId(e.id) ? "private" : "main" };
    if (t.section === "private") t.private_category = privateCategoryOf(e.id);
    if (c.description) t.description = String(c.description).slice(0, 300);
    if (c.preview_url != null && !/^https:\/\//.test(c.preview_url)) throw new Error(`catalog: preview_url must be https (${e.id})`);
    if (faces === 2) {
      const sl = c.slot_labels;
      if (!Array.isArray(sl) || sl.length !== 2 || sl.some((s) => typeof s !== "string" || !s.trim() || s.length > 40) || sl[0] === sl[1]) throw new Error(`catalog: a two-person template needs two different slot_labels (${e.id})`);
      t.slot_labels = [sl[0], sl[1]];
    } else if (c.slot_labels !== undefined) throw new Error(`catalog: slot_labels only belong to a two-person template (${e.id})`);
    out.push({ t, sort: c.sort ?? 1000 });
  }
  out.sort((a, b) => a.sort - b.sort || (a.t.id < b.t.id ? -1 : 1));
  return new Map(out.map((x) => [x.t.id, x.t]));
}
