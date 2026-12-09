// Template catalog. FACTS (faces, size, duration, active) come from the worker's own registry file (the same JSON the GPU worker loads: worker/templates.py), so the API can never
// disagree with the worker about whether a template is one-person or two-person. DISPLAY data (title, preview, slot labels, order) comes from a separate catalog file, because the
// registry deliberately has no such fields. A template is exposed and accepted ONLY if it is active in the registry AND listed in the catalog: registry-only (test, third-party,
// unreleased) templates stay invisible and cannot be submitted. Fails closed on any inconsistency (a two-person template without two slot labels, a bad id, a duplicate).
import { readFileSync, statSync } from "node:fs";
import { reviewTemplates } from "./catalog_review";

const ID_RE = /^[a-z0-9_]{1,40}$/;                // same rule as worker/templates.py ID_RE

export interface PublicTemplate {
  id: string;
  title: string;
  description?: string;
  faces: 1 | 2;
  duration_s: number;
  width: number;
  height: number;
  preview_url: string | null;
  slot_labels?: [string, string];                 // two-person only: who is "person 1" and "person 2" (the order of photo and photo_2)
  section: TemplateSection;                       // "private" = the app's Private (18+) tab; "main" = everything else. Display grouping only: consent rules are identical.
  private_category?: PrivateCategory;             // only when section is "private"
}
export type TemplateSection = "main" | "private";
export type PrivateCategory = "romance" | "kissing";
export const TEMPLATE_SECTIONS: readonly TemplateSection[] = ["main", "private"];
/** Same rule as frontend/src/private.ts: ids with the rk_ prefix are the Private (romance / kissing) templates; an id containing "kiss" is Kissing, the rest Romance. */
export const isPrivateId = (id: string): boolean => id.startsWith("rk_");
export const privateCategoryOf = (id: string): PrivateCategory => (/kiss/i.test(id) ? "kissing" : "romance");

interface RegistryEntry { id: string; frames: number; fps: number; width: number; height: number; active?: boolean; faces?: number }
interface CatalogEntry { title: string; description?: string; preview_url?: string | null; slot_labels?: unknown; sort?: number; listed?: boolean }

/** strict = the production rule: a LISTED template that fails the readiness review (restricted/third-party footage, placeholder hash, example/mock id, longer than 10 s, bad or - with
 * filesRoot - missing video file) is EXCLUDED: not listed, not accepted for a job. The rest of the catalog keeps working; the exclusion is logged (ids and reasons only) and visible in `excluded`. */
export interface CatalogOptions { strict?: boolean; filesRoot?: string }

export class Catalog {
  private items = new Map<string, PublicTemplate>();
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
      this.items = items;
      this.excluded = excluded;
      const sig = JSON.stringify(excluded);
      if (sig !== this.logged) { this.logged = sig; for (const x of excluded) console.warn(`catalog_excluded id=${x.id} reasons=${x.reasons.map((r) => r.split(":")[0]).join(",")}`); }       // field names only in the log
      this.stamp = stamp;
    } catch (e) {
      if (first) throw e;                          // at start-up: refuse to run with a bad catalog; later: keep serving the last good one
    }
  }

  list(section?: TemplateSection): PublicTemplate[] { this.reload(); const all = [...this.items.values()]; return section ? all.filter((t) => t.section === section) : all; }
  get(id: string): PublicTemplate | null { this.reload(); return typeof id === "string" ? this.items.get(id) ?? null : null; }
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
    const t: PublicTemplate = { id: e.id, title: c.title, faces, duration_s: Math.round((e.frames / e.fps) * 100) / 100, width: e.width, height: e.height, preview_url: c.preview_url ?? null, section: isPrivateId(e.id) ? "private" : "main" };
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
