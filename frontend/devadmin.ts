// DEVELOPMENT-ONLY Template Admin: upload a SOURCE MP4 against a catalogue candidate, run the existing validation CLI on it, and record a manual rights review.
// A Vite dev-server plugin (apply: "serve"): absent from `vite build`. It adds NO route to the API, changes no OpenAPI contract, and touches no worker registry.
// Everything it writes lives under out/dev_admin/ (git-ignored). It NEVER writes catalogue.json and has NO route that serves an uploaded video (devmedia.ts does that, read-only, localhost only).
// An upload also makes a poster image (ffmpeg) and lists the template in a LOCAL dev API pair, out/dev_admin/local_api/{registry,catalog}.json, that the localhost API can be pointed at; it never touches production files.
// Rights review (needs_review | rights_cleared | rejected) is a separate human record: it is independent of validation, and "rights_cleared" means "rights reviewed" only.
// All candidates (solo and duo) have controls; duo candidates are validated for exactly 2 faces.
import { spawn } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { copyFileSync, createWriteStream, existsSync, mkdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import type { IncomingMessage, ServerResponse } from "node:http";
import path from "node:path";
import type { Plugin } from "vite";
import { loadCatalogueView, type CandidateView } from "./devcatalogue.ts";
import { defaultSpaces, libraryKey, type SpacesClient } from "./devspaces.ts";

const root = path.resolve(import.meta.dirname);
const repo = path.resolve(root, "..");
export const MAX_UPLOAD_BYTES = 200 * 1024 * 1024;
export const ID_RE = /^[a-z0-9_]+$/;
export const RIGHTS_STATUSES = ["needs_review", "rights_cleared", "rejected"] as const;
export type RightsStatus = (typeof RIGHTS_STATUSES)[number];
const FIELD_MAX = 500;

export interface AdminOptions {
  dir: string;
  maxBytes: number;
  candidates: () => CandidateView[];
  /** python interpreter + path of scripts/catalogue_probe.py (Session 3's tool, read-only use). */
  probe: { python: string; script: string; timeoutMs: number };
  /** ffmpeg and ffprobe commands (poster image, size/fps/frames of an upload). A missing tool means no poster / not listed; it never breaks an upload. */
  media: { ffmpeg: string; ffprobe: string };
  /** An existing local API pair (registry.json + catalog.json) whose entries are carried into the generated one; null = none. */
  seedDir: string | null;
  /** DigitalOcean Spaces (S3-compatible). Set = every upload is also stored there (source video private, poster public) and the catalog gets an https preview_url; null/absent = files stay on this PC only. */
  spaces?: SpacesClient | null;
  /** Optional: after every sync, ADD/UPDATE the committed seed pair (registry.json + catalog.json in `seedDir`) and copy new upload videos under `filesDir` (same relative paths), so a template created here
   *  is ready for API testing from a clone. Additive, plus removal of ids the admin explicitly deleted; never runs when absent (the tests do not set it). */
  mirror?: { seedDir: string; filesDir: string } | null;
  /** Optional: at start-up, import the committed seed into an EMPTY or partial admin (a fresh clone): for every seed template whose video exists under `filesDir` and matches its SHA-256, register it as an upload
   *  (candidate or, when no candidate has that id, a created template) so the admin lists it and the local API pair serves it. Never overwrites an existing upload, never imports an id the admin deleted. */
  importSeed?: { seedDir: string; filesDir: string } | null;
}
interface Facts { width: number; height: number; fps: number; frames: number; duration_s: number }
interface SpacesRec { bucket: string; video_key: string; poster_key: string | null; preview_url: string | null; stored_at: string }
interface UploadRec { original_name: string; size_bytes: number; sha256: string; uploaded_at: string; facts?: Facts | null; spaces?: SpacesRec | null; spaces_error?: string | null }
/** A template the owner created in the admin (not from the planning catalogue). */
interface CustomRec { id: string; title: string; description: string; category: string; faces: 1 | 2; slot_labels: [string, string] | null; created_at: string }
interface ValidationRec {
  status: "pass" | "fail" | "refused" | "error"; technical: string; faces: string; reasons: string[]; sha256: string; ran_at: string; report: string | null;
}
interface RightsRec { status: RightsStatus; reviewer: string | null; reviewed_on: string | null; basis: string | null; evidence_ref: string | null; sha256: string | null }
interface EntryState { upload: UploadRec | null; validation: ValidationRec | null; rights: RightsRec }
interface State { schema_version: 1; note: string; entries: Record<string, EntryState>; /** ids hidden from the dev lists (soft delete: nothing is removed from catalogue.json or from disk) */ deleted?: string[]; /** display-name overrides (rename), by candidate id */ titles?: Record<string, string>; /** templates created with "Add template" */ custom?: Record<string, CustomRec> }

const NOTE = "Dev-only admin record. rights_cleared = rights reviewed only; it never means validated, production-approved or active. catalogue.json is never written from here.";
const blankRights = (): RightsRec => ({ status: "needs_review", reviewer: null, reviewed_on: null, basis: null, evidence_ref: null, sha256: null });
const blankEntry = (): EntryState => ({ upload: null, validation: null, rights: blankRights() });

export function isLocalHost(host: string | undefined): boolean {
  if (!host) return false;
  const h = host.toLowerCase().replace(/:\d+$/, "");
  return h === "localhost" || h === "127.0.0.1" || h === "[::1]";
}
export function isLocalOrigin(origin: string | undefined): boolean {
  if (!origin) return true; // same-origin GET/PUT from a script carries none; a present foreign Origin is refused
  try { return isLocalHost(new URL(origin).host); } catch { return false; }
}
/** An MP4 starts with a box whose type at bytes 4..8 is `ftyp`. */
export function hasFtyp(head: Buffer): boolean { return head.length >= 12 && head.subarray(4, 8).toString("latin1") === "ftyp"; }
/** "Hero street entry!" -> "hero_street_entry" (lowercase letters, digits and underscores, at most 40 characters). */
export function slugId(title: string): string { return title.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40).replace(/_+$/, ""); }
export function cleanText(v: unknown): string | null {
  if (typeof v !== "string") return null;
  const t = v.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, FIELD_MAX);
  return t || null;
}
/** Display-only: the client's file name is never used as a path. */
export function displayName(name: string): string { return (path.basename(name.replace(/\\/g, "/")).replace(/[^\w.\- ()]/g, "_") || "upload.mp4").slice(0, 120); }

function send(res: ServerResponse, status: number, body: unknown) {
  res.statusCode = status; res.setHeader("Content-Type", "application/json; charset=utf-8"); res.setHeader("Cache-Control", "no-store"); res.end(JSON.stringify(body));
}

export function defaultOptions(): AdminOptions {
  const mainRepo = repo;
  const venvPy = path.join(mainRepo, ".venv_identity", "Scripts", "python.exe");
  return {
    dir: process.env.MYTREND_ADMIN_DIR || path.join(mainRepo, "out", "dev_admin"),
    maxBytes: MAX_UPLOAD_BYTES,
    candidates: () => loadCatalogueView().view.templates,
    probe: {
      python: process.env.MYTREND_PROBE_PYTHON || (existsSync(venvPy) ? venvPy : "python"),
      script: process.env.MYTREND_PROBE_SCRIPT || (existsSync(path.join(mainRepo, "scripts", "catalogue_probe.py")) ? path.join(mainRepo, "scripts", "catalogue_probe.py") : path.join(mainRepo, ".worktrees", "template-catalogue", "scripts", "catalogue_probe.py")),
      timeoutMs: 240_000,
    },
    media: { ffmpeg: process.env.MYTREND_FFMPEG || "ffmpeg", ffprobe: process.env.MYTREND_FFPROBE || "ffprobe" },
    spaces: (() => { try { return defaultSpaces(mainRepo); } catch (e: any) { console.warn(`[dev admin] Spaces not used: ${String(e?.message || e)}`); return null; } })(),
    seedDir: process.env.MYTREND_LOCAL_API_SEED_DIR ?? path.join(mainRepo, ".worktrees", "template-catalogue", "out", "catalogue", "local_dev"),
  };
}

export function createAdminHandler(opts: AdminOptions) {
  const uploads = path.join(opts.dir, "uploads"), reports = path.join(opts.dir, "reports"), stateFile = path.join(opts.dir, "state.json");
  let chain: Promise<unknown> = Promise.resolve();
  const locked = <T,>(fn: () => Promise<T>): Promise<T> => { const r = chain.then(fn, fn); chain = r.catch(() => undefined); return r; };

  const readState = (): State => {
    try { const s = JSON.parse(readFileSync(stateFile, "utf8")); if (s && typeof s.entries === "object") return s as State; } catch { /* first run or unreadable: start empty */ }
    return { schema_version: 1, note: NOTE, entries: {} };
  };
  const writeState = (s: State) => { // atomic: temp file in the same folder, then rename
    mkdirSync(opts.dir, { recursive: true });
    const tmp = path.join(opts.dir, `.state-${randomBytes(6).toString("hex")}.tmp`);
    writeFileSync(tmp, JSON.stringify(s, null, 2), "utf8"); renameSync(tmp, stateFile);
  };
  const entryOf = (s: State, id: string): EntryState => (s.entries[id] ??= blankEntry());
  const storedPath = (id: string, sha: string) => path.join(uploads, id, `${sha}.mp4`);
  /** Candidates with the admin's rename applied (state.json `titles`); catalogue.json is never written. */
  const customView = (c: CustomRec): CandidateView => ({
    id: c.id, title: c.title, description: c.description, category: c.category, faces: c.faces, slot_labels: c.slot_labels, tier: "custom", sort: 20,
    rights_status: "unrecorded", validation: { technical: "not_run", faces: "not_run", gpu: "not_planned" }, release: { status: "custom", active: false },
    preview_url: null, preview_kind: null, target: null, origin: "proposed",
  });
  const cands = (): CandidateView[] => {
    const st = readState(); const ti = st.titles ?? {};
    const base = opts.candidates(); const have = new Set(base.map((c) => c.id));
    const all = [...base, ...Object.values(st.custom ?? {}).filter((c) => !have.has(c.id)).map(customView)];
    return all.map((c) => (typeof ti[c.id] === "string" && ti[c.id] ? { ...c, title: ti[c.id] } : c));
  };
  const find = (id: string): CandidateView | null => (ID_RE.test(id) ? cands().find((c) => c.id === id) ?? null : null);

  const publicView = () => {
    const s = readState(); const gone = new Set(s.deleted ?? []);
    return cands().filter((c) => !gone.has(c.id)).map((c) => {
      const e = s.entries[c.id] ?? blankEntry();
      return {
        id: c.id, title: c.title, category: c.category, faces: c.faces, origin: c.origin,
        admin_status: "enabled", controls_enabled: true,
        release: { status: c.release.status, active: c.release.active },
        custom: !!s.custom?.[c.id],
        upload: e.upload ? { original_name: e.upload.original_name, size_bytes: e.upload.size_bytes, sha256: e.upload.sha256, uploaded_at: e.upload.uploaded_at, spaces: e.upload.spaces ? { bucket: e.upload.spaces.bucket, stored_at: e.upload.spaces.stored_at } : null, spaces_error: e.upload.spaces_error ?? null } : null,
        validation: e.validation, rights: e.rights,
        local_gallery: !!e.upload && !!e.upload.facts, poster: e.upload ? existsSync(posterPath(c.id, e.upload.sha256)) : false,
      };
    });
  };

  const posterPath = (id: string, sha: string) => path.join(opts.dir, "previews", id, `${sha}.jpg`);
  const localApi = path.join(opts.dir, "local_api");

  function run(cmd: string, args: string[], timeoutMs: number): Promise<{ code: number | null; stdout: string }> {
    return new Promise((resolve) => {
      let stdout = ""; let done = false;
      const fin = (code: number | null) => { if (!done) { done = true; resolve({ code, stdout }); } };
      try {
        const child = spawn(cmd, args, { shell: false, windowsHide: true, stdio: ["ignore", "pipe", "ignore"] });
        const timer = setTimeout(() => { child.kill(); fin(null); }, timeoutMs);
        child.stdout.on("data", (d) => { stdout += d; });
        child.on("error", () => { clearTimeout(timer); fin(null); });
        child.on("close", (code) => { clearTimeout(timer); fin(code); });
      } catch { fin(null); }
    });
  }
  /** Size, frame rate, frame count and length of an uploaded video (ffprobe); null when unreadable or ffprobe is missing. */
  async function probeFacts(file: string): Promise<Facts | null> {
    const r = await run(opts.media.ffprobe, ["-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate,nb_frames,duration", "-of", "json", file], 30_000);
    if (r.code !== 0) return null;
    try {
      const v = JSON.parse(r.stdout).streams?.[0]; if (!v) return null;
      const [a, b] = String(v.r_frame_rate).split("/").map(Number); const fps = b ? a / b : a;
      const dur = Number(v.duration); const frames = /^\d+$/.test(String(v.nb_frames)) ? Number(v.nb_frames) : Math.round(dur * fps);
      if (!(v.width > 0 && v.height > 0 && fps > 0 && frames >= 1)) return null;
      return { width: Number(v.width), height: Number(v.height), fps, frames, duration_s: Number.isFinite(dur) && dur > 0 ? dur : frames / fps };
    } catch { return null; }
  }
  /** A poster image (one frame near the start) made from an uploaded video, kept under previews/. Best effort: false when ffmpeg is missing or fails. */
  async function makePoster(id: string, sha: string, video: string, durationS: number): Promise<boolean> {
    const out = posterPath(id, sha); mkdirSync(path.dirname(out), { recursive: true });
    const at = Math.min(1, Math.max(0, durationS / 2));
    for (const t of [at, 0]) {
      const r = await run(opts.media.ffmpeg, ["-v", "error", "-y", "-ss", t.toFixed(2), "-i", video, "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "3", out], 60_000);
      if (r.code === 0 && existsSync(out)) return true;
    }
    return false;
  }
  const atomicJson = (file: string, doc: unknown) => {
    mkdirSync(path.dirname(file), { recursive: true });
    const tmp = `${file}.${randomBytes(4).toString("hex")}.tmp`; writeFileSync(tmp, JSON.stringify(doc, null, 2), "utf8"); renameSync(tmp, file);
  };
  const readJson = (file: string): any => { try { return JSON.parse(readFileSync(file, "utf8")); } catch { return null; } };

  /** Rewrites the LOCAL dev API pair from the admin state: every non-deleted candidate with an uploaded file is listed (that is what makes it appear in the localhost gallery). Entries of the optional seed pair come first. */
  async function doSync(): Promise<void> {
    const s = readState(); const gone = new Set(s.deleted ?? []);
    const registry: any[] = [], catalog: Record<string, any> = {}; const seen = new Set<string>(); let changed = false;
    if (opts.seedDir) {
      const sr = readJson(path.join(opts.seedDir, "registry.json")), sc = readJson(path.join(opts.seedDir, "catalog.json"));
      for (const r of Array.isArray(sr?.templates) ? sr.templates : []) {
        const c = sc?.templates?.[r?.id]; if (!c || seen.has(r.id) || gone.has(r.id)) continue;
        seen.add(r.id); registry.push(r); catalog[r.id] = c;
      }
    }
    for (const c of cands()) {
      const up = s.entries[c.id]?.upload; if (!up || gone.has(c.id) || seen.has(c.id)) continue;
      const file = storedPath(c.id, up.sha256); if (!existsSync(file)) continue;
      if (!up.facts) { up.facts = await probeFacts(file); changed = true; }          // uploads made before this feature
      const f = up.facts; if (!f) continue;
      seen.add(c.id);
      registry.push({ id: c.id, file: `uploads/${c.id}/${up.sha256}.mp4`, sha256: up.sha256, frames: f.frames, fps: f.fps, width: f.width, height: f.height, mask: "box", faces: c.faces, active: true, note: "local dev upload (owner), not a production template" });
      const labels = c.slot_labels && c.slot_labels.length === 2 && c.slot_labels[0] !== c.slot_labels[1] ? c.slot_labels : ["Person on the left", "Person on the right"];
      const pv = up.spaces?.preview_url;
      catalog[c.id] = { title: c.title.slice(0, 80), description: `${c.description || "Owner-uploaded video."} (local demo)`.slice(0, 300), sort: c.sort, ...(pv && /^https:\/\//.test(pv) ? { preview_url: pv } : {}), ...(c.faces === 2 ? { slot_labels: labels } : {}) };
    }
    if (changed) writeState(s);
    const note = "GENERATED by the dev admin from out/dev_admin/state.json: LOCAL development only (not a production registry or catalog).";
    atomicJson(path.join(localApi, "registry.json"), { _generated_by: "frontend/devadmin.ts", _note: note, templates: registry });
    atomicJson(path.join(localApi, "catalog.json"), { _generated_by: "frontend/devadmin.ts", _note: note, templates: catalog });
    if (opts.mirror) mirrorToSeed(registry, catalog, gone);
  }
  /** Mirror into the committed seed (see AdminOptions.mirror): additive, plus removal of ids the admin explicitly deleted; a fresh checkout with an empty admin can never wipe it. A video that cannot be copied is skipped together with its entry. */
  function mirrorToSeed(registry: any[], catalog: Record<string, any>, gone: Set<string>) {
    const m = opts.mirror!; const sr = readJson(path.join(m.seedDir, "registry.json")), sc = readJson(path.join(m.seedDir, "catalog.json"));
    const reg: any[] = (Array.isArray(sr?.templates) ? sr.templates : []).filter((x: any) => !gone.has(x?.id)), cat: Record<string, any> = sc?.templates && typeof sc.templates === "object" ? sc.templates : {};
    for (const id of gone) delete cat[id];                                                                 // an explicit Delete in the admin removes the entry from the seed too (the video file is kept)
    for (const r of registry) {
      const dst = path.join(m.filesDir, r.file);
      if (!existsSync(dst)) {
        const src = path.join(opts.dir, r.file); if (!existsSync(src)) continue;
        mkdirSync(path.dirname(dst), { recursive: true }); copyFileSync(src, dst);
      }
      const i = reg.findIndex((x) => x.id === r.id); if (i >= 0) reg[i] = r; else reg.push(r);
      if (catalog[r.id]) cat[r.id] = catalog[r.id];
    }
    const note = "Template seed: the exact registry/catalog pair listed on the developer's localhost; videos are under templates/. Updated automatically by the dev admin (frontend/devadmin.ts), additive only.";
    atomicJson(path.join(m.seedDir, "registry.json"), { _generated_by: "frontend/devadmin.ts", _note: note, templates: reg });
    atomicJson(path.join(m.seedDir, "catalog.json"), { _generated_by: "frontend/devadmin.ts", _note: note, templates: cat });
  }
  const sync = () => locked(doSync).catch(() => undefined);
  /** See AdminOptions.importSeed. Runs once at start-up, before the first sync. */
  async function importSeed(): Promise<void> {
    const m = opts.importSeed; if (!m) return;
    const sr = readJson(path.join(m.seedDir, "registry.json")), sc = readJson(path.join(m.seedDir, "catalog.json"));
    for (const r of Array.isArray(sr?.templates) ? sr.templates : []) {
      try {
        const id = String(r?.id ?? ""); if (!ID_RE.test(id) || !/^[0-9a-f]{64}$/.test(String(r?.sha256 ?? "")) || typeof r?.file !== "string") continue;
        const src = path.resolve(m.filesDir, r.file); if (!src.startsWith(path.resolve(m.filesDir) + path.sep) || !existsSync(src)) continue;
        let st = readState(); if ((st.deleted ?? []).includes(id) || st.entries[id]?.upload) continue;
        const hash = createHash("sha256").update(readFileSync(src)).digest("hex"); if (hash !== r.sha256) continue;      // a changed or corrupt file is never imported
        if (!cands().some((c) => c.id === id)) {
          const c = sc?.templates?.[id] ?? {}; const cat = /category=([a-z0-9_]{1,40})/.exec(String(r.note ?? ""))?.[1] ?? "custom"; const faces: 1 | 2 = r.faces === 2 ? 2 : 1;
          const slots: [string, string] | null = faces === 2 && Array.isArray(c.slot_labels) && c.slot_labels.length === 2 && c.slot_labels[0] !== c.slot_labels[1] ? [String(c.slot_labels[0]), String(c.slot_labels[1])] : faces === 2 ? ["Person on the left", "Person on the right"] : null;
          st = readState(); st.custom = { ...(st.custom ?? {}), [id]: { id, title: String(c.title ?? id).slice(0, 80), description: String(c.description ?? "").replace(/ \(local demo\)$/, "").slice(0, 280), category: cat, faces, slot_labels: slots, created_at: new Date().toISOString() } }; writeState(st);
        }
        const dst = storedPath(id, hash); mkdirSync(path.dirname(dst), { recursive: true }); if (!existsSync(dst)) copyFileSync(src, dst);
        const facts: Facts = { width: Number(r.width), height: Number(r.height), fps: Number(r.fps), frames: Number(r.frames), duration_s: Number(r.frames) / Number(r.fps) };
        st = readState(); const e = entryOf(st, id);
        e.upload = { original_name: `${id}.mp4`, size_bytes: statSync(dst).size, sha256: hash, uploaded_at: new Date().toISOString(), facts }; writeState(st);
        void makePoster(id, hash, dst, facts.duration_s);
      } catch { /* one bad seed entry never blocks the others */ }
    }
  }
  void (opts.importSeed ? locked(importSeed).catch(() => undefined) : Promise.resolve()).then(() => sync());           // the pair exists from the start, so the API can be pointed at it

  const isGone = (id: string) => (readState().deleted ?? []).includes(id);
  /** Soft delete / restore: only the dev lists change (a list of hidden ids in state.json). catalogue.json, uploaded files and records are kept. */
  function setDeleted(res: ServerResponse, c: CandidateView, gone: boolean) {
    return locked(async () => {
      const s = readState(); const set = new Set(s.deleted ?? []);
      if (gone) set.add(c.id); else set.delete(c.id);
      s.deleted = [...set].sort(); writeState(s);
      send(res, 200, { id: c.id, deleted: gone });
      void sync();
    });
  }

  /** Stores the uploaded video (private) and its poster (public-read) in the Space. Best effort: a failure is recorded on the upload (`spaces_error`) and never loses or blocks the local copy. */
  async function pushToSpaces(c: CandidateView, up: UploadRec): Promise<void> {
    const sp = opts.spaces; if (!sp) return;
    try {
      const vKey = libraryKey(c.id, up.sha256, "video");
      if (!(await sp.exists(vKey))) await sp.putFile(vKey, storedPath(c.id, up.sha256), "video/mp4", up.sha256);
      let pKey: string | null = null; let preview: string | null = null;
      const poster = posterPath(c.id, up.sha256);
      if (existsSync(poster)) {
        pKey = libraryKey(c.id, up.sha256, "poster");
        const pb = readFileSync(poster);
        await sp.putFile(pKey, poster, "image/jpeg", createHash("sha256").update(pb).digest("hex"), { publicRead: true });
        preview = sp.publicUrl(pKey);
      }
      up.spaces = { bucket: sp.bucket, video_key: vKey, poster_key: pKey, preview_url: preview, stored_at: new Date().toISOString() }; up.spaces_error = null;
    } catch (e: any) { up.spaces = null; up.spaces_error = String(e?.message || e).slice(0, 200); }
  }

  /** "Add template": creates a new template record (no video yet). The id comes from the title and is made unique; the video is then uploaded like any other candidate. */
  async function create(req: IncomingMessage, res: ServerResponse) {
    let raw = ""; let over = false;
    await new Promise<void>((resolve) => { req.on("data", (d) => { raw += d; if (raw.length > 5_000) { over = true; req.destroy(); resolve(); } }); req.on("end", () => resolve()); req.on("error", () => resolve()); });
    if (over) return send(res, 413, { error: "Body too large." });
    let b: any; try { b = JSON.parse(raw); } catch { return send(res, 400, { error: "Send JSON {\"title\", \"faces\"}." }); }
    const title = cleanText(b?.title)?.slice(0, 80); if (!title) return send(res, 400, { error: "A title is required." });
    if (b?.faces !== 1 && b?.faces !== 2) return send(res, 400, { error: "faces must be 1 (one person) or 2 (two people)." });
    const faces = b.faces as 1 | 2;
    const description = cleanText(b.description)?.slice(0, 280) ?? "";
    const category = cleanText(b.category)?.toLowerCase().replace(/[^a-z0-9_]+/g, "_").slice(0, 40) || "custom";
    let slots: [string, string] | null = null;
    if (faces === 2) {
      const l = cleanText(b.slot_left)?.slice(0, 40) ?? "Person on the left", r = cleanText(b.slot_right)?.slice(0, 40) ?? "Person on the right";
      if (l === r) return send(res, 400, { error: "The two people need different labels." });
      slots = [l, r];
    }
    let stem = slugId(title); if (category === "romance_kissing" && !stem.startsWith("rk_")) stem = `rk_${stem}`.slice(0, 40);   // the gallery keeps rk_ ids in its Private (18+) section; the prefix makes that automatic
    if (stem.length < 2) return send(res, 400, { error: "The title needs at least two letters or digits." });
    return locked(async () => {
      const s = readState(); const taken = new Set([...opts.candidates().map((c) => c.id), ...Object.keys(s.custom ?? {}), ...Object.keys(s.entries)]);
      let id = stem, n = 2; while (taken.has(id)) { const suffix = `_${n++}`; id = stem.slice(0, 40 - suffix.length) + suffix; }
      const rec: CustomRec = { id, title, description, category, faces, slot_labels: slots, created_at: new Date().toISOString() };
      s.custom = { ...(s.custom ?? {}), [id]: rec }; writeState(s);
      send(res, 200, { id, title, faces });
    });
  }

  async function publish(res: ServerResponse, c: CandidateView) {
    if (!opts.spaces) return send(res, 409, { error: "DigitalOcean Spaces is not configured (set S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY, then restart the dev server)." });
    return locked(async () => {
      const s = readState(); const e = entryOf(s, c.id);
      if (!e.upload) return send(res, 409, { error: "Upload a source MP4 first." });
      await pushToSpaces(c, e.upload); writeState(s);
      if (e.upload.spaces_error) return send(res, 502, { error: e.upload.spaces_error });
      send(res, 200, { id: c.id, spaces: e.upload.spaces }); void sync();
    });
  }

  async function upload(req: IncomingMessage, res: ServerResponse, c: CandidateView, query: URLSearchParams) {
    const name = query.get("filename") || "";
    if (path.extname(name).toLowerCase() !== ".mp4") return send(res, 415, { error: "Only .mp4 files are accepted (give ?filename=name.mp4)." });
    const declared = Number(req.headers["content-length"]);
    if (Number.isFinite(declared) && declared > opts.maxBytes) { req.resume(); return send(res, 413, { error: `File too large (limit ${Math.round(opts.maxBytes / 1048576)} MB).` }); }
    mkdirSync(uploads, { recursive: true });
    const tmp = path.join(uploads, `.tmp-${randomBytes(8).toString("hex")}`);
    const out = createWriteStream(tmp, { flags: "wx" });
    const hash = createHash("sha256"); let size = 0; let head = Buffer.alloc(0); let failed: { status: number; error: string } | null = null;
    const done = new Promise<void>((resolve) => {
      req.on("data", (chunk: Buffer) => {
        if (failed) return;
        size += chunk.length;
        if (size > opts.maxBytes) { failed = { status: 413, error: `File too large (limit ${Math.round(opts.maxBytes / 1048576)} MB).` }; out.destroy(); req.unpipe(); req.resume(); return; }
        if (head.length < 12) head = Buffer.concat([head, chunk]).subarray(0, 12);
        hash.update(chunk); if (!out.write(chunk)) { req.pause(); out.once("drain", () => req.resume()); }
      });
      req.on("end", () => out.end(() => resolve()));
      req.on("error", () => { failed ??= { status: 400, error: "Upload interrupted." }; out.destroy(); resolve(); });
      out.on("error", () => { failed ??= { status: 500, error: "Could not write the upload." }; resolve(); });
      out.on("close", () => resolve());
    });
    await done;
    const cleanup = () => { try { rmSync(tmp, { force: true }); } catch { /* ignore */ } };
    if (failed) { cleanup(); const f = failed as { status: number; error: string }; return send(res, f.status, { error: f.error }); }
    if (size === 0) { cleanup(); return send(res, 400, { error: "Empty upload." }); }
    if (!hasFtyp(head)) { cleanup(); return send(res, 415, { error: "Not an MP4 file (no ftyp signature)." }); }
    const sha = hash.digest("hex");
    return locked(async () => {
      const dir = path.join(uploads, c.id); mkdirSync(dir, { recursive: true });
      const dest = storedPath(c.id, sha);
      if (existsSync(dest)) cleanup(); else renameSync(tmp, dest);
      const s = readState(); const e = entryOf(s, c.id);
      if (e.upload && e.upload.sha256 !== sha) { try { rmSync(storedPath(c.id, e.upload.sha256), { force: true }); rmSync(posterPath(c.id, e.upload.sha256), { force: true }); } catch { /* ignore */ } }
      const facts = await probeFacts(dest);                                                  // null when ffprobe is missing or the file is not a readable video: the upload is still stored
      if (facts && !existsSync(posterPath(c.id, sha))) await makePoster(c.id, sha, dest, facts.duration_s);
      if (!e.upload || e.upload.sha256 !== sha) { e.validation = null; e.rights = blankRights(); } // a different file invalidates earlier results and the rights review
      e.upload = { original_name: displayName(name), size_bytes: size, sha256: sha, uploaded_at: new Date().toISOString(), facts };
      await pushToSpaces(c, e.upload);                                                       // no-op without Spaces settings; on failure the local copy is kept and the error is shown
      writeState(s);
      send(res, 200, { id: c.id, upload: e.upload });
      void sync();
    });
  }

  function runProbe(file: string, faces: number): Promise<{ code: number | null; stdout: string; stderr: string; spawnError?: string }> {
    return new Promise((resolve) => {
      let stdout = "", stderr = ""; let settled = false;
      const fin = (r: { code: number | null; stdout: string; stderr: string; spawnError?: string }) => { if (!settled) { settled = true; resolve(r); } };
      const child = spawn(opts.probe.python, ["-I", opts.probe.script, "--file", file, "--faces", String(faces), "--json"], { shell: false, windowsHide: true });
      const timer = setTimeout(() => { child.kill(); fin({ code: null, stdout, stderr, spawnError: "validation timed out" }); }, opts.probe.timeoutMs);
      child.stdout.on("data", (d) => { stdout += d; }); child.stderr.on("data", (d) => { stderr += d; });
      child.on("error", (e) => { clearTimeout(timer); fin({ code: null, stdout, stderr, spawnError: String(e.message) }); });
      child.on("close", (code) => { clearTimeout(timer); fin({ code, stdout, stderr }); });
    });
  }

  async function validate(res: ServerResponse, c: CandidateView) {
    const s0 = readState(); const up = s0.entries[c.id]?.upload;
    if (!up) return send(res, 409, { error: "Upload a source MP4 for this candidate first." });
    const file = storedPath(c.id, up.sha256);
    if (!existsSync(file)) return send(res, 409, { error: "The stored file is missing; upload it again." });
    if (!existsSync(opts.probe.script)) return finish({ status: "error", technical: "not_run", faces: "unavailable", reasons: ["The validation tool (scripts/catalogue_probe.py) was not found on this PC."], report: null });
    const r = await runProbe(file, c.faces);
    if (r.spawnError) return finish({ status: "error", technical: "not_run", faces: "unavailable", reasons: [r.spawnError], report: null });
    let rep: any = null; try { rep = JSON.parse(r.stdout); } catch { /* not JSON: refused or usage error */ }
    if (!rep || r.code === 2) return finish({ status: "refused", technical: "not_run", faces: "not_run", reasons: [(r.stdout || r.stderr || "The validator refused this file.").trim().slice(0, 400)], report: null });
    const reasons: string[] = [];
    for (const f of rep.failures ?? []) reasons.push(typeof f === "string" ? f : `${f.name}: ${f.detail}`);
    for (const ch of rep.technical === "fail" ? (rep.checks ?? []).filter((x: any) => x.status === "fail") : []) { const t = `${ch.name}: ${ch.detail}`; if (!reasons.includes(t)) reasons.push(t); }
    const faces = String(rep.face_check?.faces ?? "not_run");
    for (const ch of (rep.face_check?.checks ?? []).filter((x: any) => x.status === "fail" || x.status === "unavailable")) reasons.push(`${ch.name}: ${ch.detail}`);
    if (faces === "unavailable") reasons.push(rep.face_check?.reason ? String(rep.face_check.reason) : "Face validation is unavailable on this PC (model, numpy or onnxruntime missing); it is NOT counted as a pass.");
    const technical = String(rep.technical ?? "fail");
    mkdirSync(reports, { recursive: true });
    const reportName = `${c.id}_${up.sha256.slice(0, 12)}.json`;
    writeFileSync(path.join(reports, reportName), JSON.stringify(rep, null, 2), "utf8");
    return finish({ status: technical === "pass" && faces === "pass" ? "pass" : "fail", technical, faces, reasons, report: `reports/${reportName}` });

    function finish(v: Omit<ValidationRec, "sha256" | "ran_at">) {
      return locked(async () => {
        const s = readState(); const e = entryOf(s, c.id);
        if (!e.upload || e.upload.sha256 !== up!.sha256) return send(res, 409, { error: "The file changed while validating; run it again." });
        e.validation = { ...v, sha256: up!.sha256, ran_at: new Date().toISOString() };
        writeState(s); send(res, 200, { id: c.id, validation: e.validation });
      });
    }
  }

  /** Rename (display name only): an empty title restores the catalogue's own name. Stored in state.json; the id, files and catalogue.json are untouched. */
  async function rename(req: IncomingMessage, res: ServerResponse, c: CandidateView) {
    let raw = ""; let over = false;
    await new Promise<void>((resolve) => { req.on("data", (d) => { raw += d; if (raw.length > 2_000) { over = true; req.destroy(); resolve(); } }); req.on("end", () => resolve()); req.on("error", () => resolve()); });
    if (over) return send(res, 413, { error: "Body too large." });
    let b: any; try { b = JSON.parse(raw); } catch { return send(res, 400, { error: "Send JSON {\"title\": \"...\"}." }); }
    if (typeof b?.title !== "string") return send(res, 400, { error: "title must be text (empty restores the original name)." });
    const title = b.title.replace(/[ -]/g, " ").trim().slice(0, 80);
    return locked(async () => {
      const s = readState(); const ti = { ...(s.titles ?? {}) };
      if (title) ti[c.id] = title; else delete ti[c.id];
      s.titles = ti; writeState(s);
      send(res, 200, { id: c.id, title: title || null });
      void sync();
    });
  }

  async function review(req: IncomingMessage, res: ServerResponse, c: CandidateView) {
    let raw = ""; let over = false;
    await new Promise<void>((resolve) => { req.on("data", (d) => { raw += d; if (raw.length > 20_000) { over = true; req.destroy(); resolve(); } }); req.on("end", () => resolve()); req.on("error", () => resolve()); });
    if (over) return send(res, 413, { error: "Body too large." });
    let b: any; try { b = JSON.parse(raw); } catch { return send(res, 400, { error: "Send JSON." }); }
    if (!RIGHTS_STATUSES.includes(b?.decision)) return send(res, 400, { error: `decision must be one of ${RIGHTS_STATUSES.join(", ")}.` });
    const decision = b.decision as RightsStatus;
    return locked(async () => {
      const s = readState(); const e = entryOf(s, c.id);
      if (!e.upload) return send(res, 409, { error: "Upload a source MP4 first: a rights review is tied to the exact file (its SHA-256)." });
      if (decision === "needs_review") { e.rights = blankRights(); writeState(s); return send(res, 200, { id: c.id, rights: e.rights }); }
      const reviewer = cleanText(b.reviewer), basis = cleanText(b.basis), evidence = cleanText(b.evidence_ref);
      if (!reviewer || !basis || !evidence) return send(res, 400, { error: "reviewer, basis (source and rights basis) and evidence_ref are all required." });
      e.rights = { status: decision, reviewer, reviewed_on: new Date().toISOString().slice(0, 10), basis, evidence_ref: evidence, sha256: e.upload.sha256 };
      writeState(s); send(res, 200, { id: c.id, rights: e.rights });
    });
  }

  return async function handle(req: IncomingMessage, res: ServerResponse, next: () => void) {
    const [pathname, qs = ""] = (req.url || "").split("?");
    if (!pathname.startsWith("/__dev/admin")) return next();
    try {
      if (!isLocalHost(req.headers.host)) return send(res, 403, { error: "Admin is available from localhost only." });
      if (!isLocalOrigin(req.headers.origin as string | undefined)) return send(res, 403, { error: "Cross-origin requests are refused." });
      const method = req.method || "GET";
      if (pathname === "/__dev/admin/state" && method === "GET") { const visible = publicView(), gone = new Set(readState().deleted ?? []); return send(res, 200, { dir: "out/dev_admin", spaces: opts.spaces ? { configured: true, bucket: opts.spaces.bucket } : { configured: false, bucket: null }, max_upload_bytes: opts.maxBytes, solo_enabled: visible.filter((c) => c.faces === 1).length, duo_enabled: visible.filter((c) => c.faces === 2).length, candidates: visible, deleted: opts.candidates().filter((c) => gone.has(c.id)).map((c) => ({ id: c.id, title: c.title })) }); }
      if (pathname === "/__dev/admin/create") { if (method !== "POST") return send(res, 405, { error: "POST only" }); return await create(req, res); }
      const m = /^\/__dev\/admin\/(upload|validate|review|delete|restore|rename|publish)\/([^/]+)$/.exec(pathname);
      if (!m) return send(res, 404, { error: "Not found" });
      const [, action, rawId] = m; const id = decodeURIComponent(rawId);
      const want = action === "upload" ? "PUT" : "POST";
      if (method !== want) return send(res, 405, { error: `${want} only` });
      const c = find(id);
      if (!c) { req.resume(); return send(res, 404, { error: "Unknown candidate id." }); }
      if (action === "delete") return await setDeleted(res, c, true);
      if (action === "restore") return await setDeleted(res, c, false);
      if (isGone(c.id)) { req.resume(); return send(res, 404, { error: "Unknown candidate id." }); }
      if (action === "upload") return await upload(req, res, c, new URLSearchParams(qs));
      if (action === "rename") return await rename(req, res, c);
      if (action === "validate") return await validate(res, c);
      if (action === "publish") return await publish(res, c);
      return await review(req, res, c);
    } catch (e: any) {
      if (!res.headersSent) send(res, 500, { error: String(e?.message || e).slice(0, 160) });
    }
  };
}

export function devAdmin(): Plugin {
  return {
    name: "mytrend-dev-admin",
    apply: "serve",
    configureServer(server) {
      const mirror = process.env.MYTREND_SEED_MIRROR === "0" ? null : { seedDir: path.join(repo, "deploy", "templates_seed"), filesDir: path.join(repo, "templates") };
      const importSeed = process.env.MYTREND_SEED_IMPORT === "0" ? null : { seedDir: path.join(repo, "deploy", "templates_seed"), filesDir: path.join(repo, "templates") };
      server.middlewares.use(createAdminHandler({ ...defaultOptions(), mirror, importSeed }));
    },
  };
}
