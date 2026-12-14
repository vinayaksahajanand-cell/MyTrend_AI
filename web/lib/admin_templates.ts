// OWNER-ONLY template admin for the production API: upload a SOURCE template video, check it, list it, delete it. It STAGES templates; it does not publish them.
// Publishing (bake the AI label, build registry.json, compute the TEMPLATES_REGISTRY_SHA256 pin, upload to the bucket) stays with scripts/publish_template.py, which needs Python and ffmpeg
// and an owner decision. This module writes the SAME on-disk layout as the dev admin (frontend/devadmin.ts) under ADMIN_TEMPLATES_DIR, so that script reads it with --admin-dir unchanged:
//   state.json                      entries[id].upload {original_name,size_bytes,sha256,uploaded_at,facts}, custom[id], deleted[]
//   uploads/<id>/<sha256>.mp4       the source video
//   local_api/registry.json, catalog.json   the staged pair (never read by the API's own catalog unless the operator points TEMPLATE_REGISTRY_PATH/CATALOG_PATH at it)
// FAILS CLOSED and stays invisible: with ADMIN_TOKEN_SHA256 or ADMIN_TEMPLATES_DIR unset every admin route answers the same 404 as an unknown path.
// The owner token is NOT a user JWT and NOT a partner key (mtk_): it is a separate random secret; only its SHA-256 is configured on the server. Comparison is constant-time.
import { createHash, timingSafeEqual } from "node:crypto";
import { spawn } from "node:child_process";
import { promises as fs } from "node:fs";
import path from "node:path";
import { parseFaceSelection, type FaceSelection } from "./face_selection";
import { DEFAULT_RENDER, parseRenderSettings, type RenderSettings } from "./render_settings";
import { parseSegments, type SegmentPart } from "./segments";
import { checkMatteFacts, contactStoredPath, summarize, type ContactInput, type ContactPack, type ContactSummary } from "./contact";
import { ApiError } from "./errors";
import { bearerToken } from "./auth";
import { checkAdminDevice, maxDevicesFromEnv } from "./admin_devices";

export const ADMIN_MAX_BYTES = 200 * 1024 * 1024;
export const ADMIN_MAX_SECONDS = 15;                       // same rule as the worker (Limits.max_template_seconds) and the strict catalog review
export const ADMIN_ID_RE = /^[a-z0-9_]{1,40}$/;
const SHA_RE = /^[0-9a-f]{64}$/;
const TOKEN_HASH_RE = /^[0-9a-f]{64}$/;

type Env = Record<string, string | undefined>;
export interface Facts { width: number; height: number; fps: number; frames: number; duration_s: number }
export type Probe = (file: string) => Promise<Facts>;

export interface AdminConfig { tokenSha256: string; dir: string; ffprobe: string; ffmpeg?: string; labelPng?: string; /** most devices that may use the owner token (default 4 from the env; absent or 0 = not enforced) */ maxDevices?: number }
/** null = admin is not enabled (the routes then behave like unknown paths). */
export function adminConfigFromEnv(env: Env = process.env): AdminConfig | null {
  const tokenSha256 = (env.ADMIN_TOKEN_SHA256 ?? "").trim().toLowerCase();
  const dir = (env.ADMIN_TEMPLATES_DIR ?? "").trim();
  if (!tokenSha256 || !dir) return null;
  if (!TOKEN_HASH_RE.test(tokenSha256)) return null;       // a malformed setting must not enable anything
  return { tokenSha256, dir: path.resolve(dir), ffprobe: (env.ADMIN_FFPROBE ?? "ffprobe").trim() || "ffprobe", ffmpeg: (env.ADMIN_FFMPEG ?? "ffmpeg").trim() || "ffmpeg", labelPng: (env.ADMIN_LABEL_PNG ?? "").trim() || undefined, maxDevices: maxDevicesFromEnv(env) };
}

const NOT_FOUND = () => new ApiError("NOT_FOUND", "no such route", 404, "No such route.");

/** Throws the generic 404 when admin is off, 401 for a missing/wrong owner token. Returns the config. */
export function requireAdmin(req: Request, cfg: AdminConfig | null): AdminConfig {
  if (!cfg) throw NOT_FOUND();
  const tok = bearerToken(req);
  const got = createHash("sha256").update(tok).digest();
  const want = Buffer.from(cfg.tokenSha256, "hex");
  if (got.length !== want.length || !timingSafeEqual(got, want)) { console.warn("admin_rejected"); throw new ApiError("UNAUTHENTICATED", "wrong owner token"); }
  checkAdminDevice(req, cfg.dir, cfg.maxDevices ?? 0);          // only after the token is right: the first N devices are registered, the next one is refused (403)
  return cfg;
}

// ---- input rules
export function slugId(title: string): string { return title.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40).replace(/_+$/, ""); }
function text(v: unknown, max: number): string | null {
  if (typeof v !== "string") return null;
  const t = v.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, max);
  return t || null;
}
const bad = (why: string) => new ApiError("INVALID_REQUEST", why, 400, "The template request is not valid: " + why);
/** An MP4 starts with a box whose type at bytes 4..8 is `ftyp`. */
export function hasFtyp(head: Buffer): boolean { return head.length >= 12 && head.subarray(4, 8).toString("latin1") === "ftyp"; }

// ---- state (same shape as the dev admin's state.json; unknown keys are preserved)
interface UploadRec { original_name: string; size_bytes: number; sha256: string; uploaded_at: string; facts: Facts }
export type Approval = "pending" | "approved" | "rejected";
/** `partner` (a partner key id) marks a template registered by a partner through /v1/partner/templates: it is private to that key and goes live only after approval (see lib/partner_templates.ts). */
interface CustomRec { id: string; title: string; description: string; category: string; faces: 1 | 2; slot_labels: [string, string] | null; created_at: string; partner?: string; approval?: Approval; reject_reason?: string; rights_declared_at?: string; face_selection?: FaceSelection; render_settings?: RenderSettings; segments?: SegmentPart[]; contact?: ContactPack[] }
export interface PublishedRec { file: string; sha256: string; source_sha256: string; at: string }
export interface State { schema_version: 1; note: string; entries: Record<string, { upload: UploadRec | null; validation: unknown; rights: unknown }>; deleted?: string[]; custom?: Record<string, CustomRec>; published?: Record<string, PublishedRec>; [k: string]: unknown }
const NOTE = "Staged by the production admin API. Publishing is the admin's Publish button (POST /v1/admin/templates/<id>/publish) or scripts/publish_template.py.";
const blankRights = () => ({ status: "needs_review", reviewer: null, reviewed_on: null, basis: null, evidence_ref: null, sha256: null });

export interface StagedTemplate { partner?: string; approval?: Approval; reject_reason?: string; id: string; title: string; description: string; category: string; faces: 1 | 2; slot_labels: [string, string] | null; sha256: string; size_bytes: number; duration_s: number; frames: number; fps: number; width: number; height: number; uploaded_at: string; validation: string; published: boolean; face_selection?: FaceSelection; render_settings: RenderSettings; segments?: SegmentPart[]; contact?: ContactSummary[] }

/** Removes a template's upload folder when it holds nothing (rmdir fails, harmlessly, if a file is still there). */
const dropEmpty = (dir: string) => fs.rmdir(dir).catch(() => undefined);

// One writer at a time per process (state.json is a read-modify-write file).
let chain: Promise<unknown> = Promise.resolve();
export function locked<T>(fn: () => Promise<T>): Promise<T> { const run = chain.then(fn, fn); chain = run.catch(() => undefined); return run; }

export async function readJson<T>(file: string, fallback: T): Promise<T> {
  try { return JSON.parse(await fs.readFile(file, "utf8")) as T; } catch (e) { if ((e as NodeJS.ErrnoException).code === "ENOENT") return fallback; throw e; }
}
export async function writeJsonAtomic(file: string, doc: unknown) {
  await fs.mkdir(path.dirname(file), { recursive: true });
  const tmp = file + ".tmp-" + process.pid + "-" + Date.now();
  await fs.writeFile(tmp, JSON.stringify(doc, null, 2) + "\n", { mode: 0o600 });
  await fs.rename(tmp, file);
}
export const emptyState = (): State => ({ schema_version: 1, note: NOTE, entries: {}, deleted: [], custom: {} });

export function view(id: string, st: State): StagedTemplate | null {
  const e = st.entries[id], c = st.custom?.[id];
  if (!e?.upload || !c || (st.deleted ?? []).includes(id)) return null;
  const v = e.validation as { status?: string; sha256?: string } | null;
  return { ...(c.partner ? { partner: c.partner, approval: c.approval ?? "pending", ...(c.reject_reason ? { reject_reason: c.reject_reason } : {}) } : {}), id, title: c.title, description: c.description, category: c.category, faces: c.faces, slot_labels: c.slot_labels, sha256: e.upload.sha256, size_bytes: e.upload.size_bytes,
    duration_s: e.upload.facts.duration_s, frames: e.upload.facts.frames, fps: e.upload.facts.fps, width: e.upload.facts.width, height: e.upload.facts.height, uploaded_at: e.upload.uploaded_at,
    validation: v && v.sha256 === e.upload.sha256 && v.status ? v.status : "not_run", published: st.published?.[id]?.source_sha256 === e.upload.sha256,
    ...(c.faces === 2 ? { face_selection: c.face_selection ?? { mode: "default" as const } } : {}), render_settings: c.render_settings ?? DEFAULT_RENDER, ...(c.segments?.length ? { segments: c.segments } : {}), ...(summarize(c.contact) ? { contact: summarize(c.contact) } : {}) };
}

/** Rewrites local_api/{registry,catalog}.json from the state (the pair scripts/publish_template.py reads). Only staged, not deleted templates. */
async function writeLocalApi(dir: string, st: State) {
  const templates: unknown[] = []; const catalog: Record<string, unknown> = {};
  for (const id of Object.keys(st.entries).sort()) {
    const t = view(id, st); const e = st.entries[id];
    if (!t || !e.upload) continue;
    const f = e.upload.facts;
    templates.push({ id, file: `uploads/${id}/${e.upload.sha256}.mp4`, sha256: e.upload.sha256, frames: f.frames, fps: f.fps, width: f.width, height: f.height, mask: "box", faces: t.faces, active: true });
    catalog[id] = { title: t.title, description: t.description, ...(t.faces === 2 ? { slot_labels: t.slot_labels } : {}), sort: 1000 };
  }
  await writeJsonAtomic(path.join(dir, "local_api", "registry.json"), { _note: NOTE, templates });
  await writeJsonAtomic(path.join(dir, "local_api", "catalog.json"), { _note: NOTE, templates: catalog });
}

export async function listStaged(cfg: AdminConfig): Promise<StagedTemplate[]> {
  const st = await readJson<State>(path.join(cfg.dir, "state.json"), emptyState());
  return Object.keys(st.entries).sort().map((id) => view(id, st)).filter((x): x is StagedTemplate => !!x);
}
export async function getStaged(cfg: AdminConfig, id: string): Promise<StagedTemplate> {
  if (!ADMIN_ID_RE.test(id)) throw NOT_FOUND();
  const st = await readJson<State>(path.join(cfg.dir, "state.json"), emptyState());
  const t = view(id, st);
  if (!t) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
  return t;
}

/** The staged SOURCE video of one template, for the owner's preview player. Only a path that state.json names and whose name is the recorded sha256 is read. */
export async function readStagedVideo(cfg: AdminConfig, id: string): Promise<Buffer> {
  if (!ADMIN_ID_RE.test(id)) throw NOT_FOUND();
  const st = await readJson<State>(path.join(cfg.dir, "state.json"), emptyState());
  const e = st.entries[id];
  const sha = e?.upload?.sha256;
  if (!sha || !SHA_RE.test(sha)) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
  try { return await fs.readFile(path.join(cfg.dir, "uploads", id, sha + ".mp4")); }
  catch { throw new ApiError("NOT_FOUND", "video file missing", 404, "The video file is missing on the server."); }
}

/** ffprobe: width, height, fps, frames, duration of the first video stream. Anything unreadable is refused (fails closed: the 15 s rule must be checkable). */
export function ffprobeFacts(cmd: string, timeoutMs = 30000): Probe {
  return (file) => new Promise<Facts>((resolve, reject) => {
    const p = spawn(cmd, ["-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries", "stream=width,height,avg_frame_rate,nb_read_frames:format=duration", "-of", "json", file], { stdio: ["ignore", "pipe", "ignore"] });
    let out = ""; let done = false;
    const finish = (fn: () => void) => { if (!done) { done = true; clearTimeout(t); fn(); } };
    const t = setTimeout(() => { p.kill("SIGKILL"); finish(() => reject(new Error("ffprobe timeout"))); }, timeoutMs);
    p.stdout.on("data", (d) => { out += d; if (out.length > 100_000) p.kill("SIGKILL"); });
    p.on("error", () => finish(() => reject(new Error("ffprobe not available"))));
    p.on("close", (code) => finish(() => {
      try {
        if (code !== 0) throw new Error("ffprobe failed");
        const j = JSON.parse(out); const s = j.streams?.[0]; const [n, d] = String(s?.avg_frame_rate ?? "0/1").split("/").map(Number);
        const fps = d ? n / d : 0; const frames = Number(s?.nb_read_frames); const width = Number(s?.width), height = Number(s?.height);
        if (!(fps > 0) || !(frames >= 1) || !(width >= 1) || !(height >= 1)) throw new Error("unreadable video");
        resolve({ width, height, fps: Math.round(fps * 1000) / 1000, frames, duration_s: Math.round((frames / fps) * 100) / 100 });
      } catch (e) { reject(e); }
    }));
  });
}

/** `partner`: set only by the partner template route. `maxTemplates` is checked under the same lock as the write, so two parallel uploads cannot pass the limit together. */
export interface NewTemplate { video: Buffer; originalName: string; title: string; description: string; category: string; faces: 1 | 2; slotLabels: [string, string] | null; id?: string; partner?: { keyId: string; maxTemplates: number } }

/** Parses the multipart form of POST /v1/admin/templates. Fields: video (file), title, description?, category?, faces (1|2), slot_label_1/slot_label_2 (two-person), id?. */
export async function parseNewTemplate(fd: FormData): Promise<NewTemplate> {
  const allowed = new Set(["video", "title", "description", "category", "faces", "slot_label_1", "slot_label_2", "id"]);
  const seen = new Set<string>(); const f: Record<string, string> = {}; let video: Buffer | null = null; let originalName = "upload.mp4";
  for (const [name, value] of fd.entries()) {
    if (seen.has(name) || !allowed.has(name)) throw bad("unexpected or repeated field");
    seen.add(name);
    if (typeof value === "string") { if (name === "video") throw bad("video must be a file"); f[name] = value; }
    else { if (name !== "video") throw bad("a file where text was expected"); if (value.size > ADMIN_MAX_BYTES) throw bad("video too large"); video = Buffer.from(await value.arrayBuffer()); originalName = path.basename(value.name || "upload.mp4").replace(/[^\w.\- ()]/g, "_").slice(0, 120); }
  }
  if (!video || video.length === 0) throw bad("video is required");
  if (video.length > ADMIN_MAX_BYTES) throw bad("video too large");
  if (!hasFtyp(video.subarray(0, 16))) throw bad("the file is not an MP4");
  const title = text(f.title, 80); if (!title) throw bad("title is required (at most 80 characters)");
  const faces = f.faces === "2" ? 2 : f.faces === "1" ? 1 : null; if (!faces) throw bad("faces must be 1 or 2");
  let slotLabels: [string, string] | null = null;
  if (faces === 2) {
    const a = text(f.slot_label_1, 40) ?? "Person on the left", b = text(f.slot_label_2, 40) ?? "Person on the right";
    if (a === b) throw bad("the two slot labels must differ");
    slotLabels = [a, b];
  } else if (f.slot_label_1 !== undefined || f.slot_label_2 !== undefined) throw bad("slot labels belong to a two-person template");
  let category = (text(f.category, 40) ?? "general").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "general";
  let id = f.id !== undefined ? f.id.trim() : slugId(title);
  if (category === "romance_kissing" && !id.startsWith("rk_")) id = `rk_${id}`.slice(0, 40);     // same private-section rule as the dev admin
  if (!ADMIN_ID_RE.test(id)) throw bad("id must be lowercase letters, digits and underscores (1-40)");
  return { video, originalName, title, description: (text(f.description, 300) ?? ""), category, faces, slotLabels, id };
}

/** Stores one template. Refuses an id that is already staged (never overwrites), a video longer than 15 s, or one ffprobe cannot read. */
export function stageTemplate(cfg: AdminConfig, n: NewTemplate, probe: Probe = ffprobeFacts(cfg.ffprobe), now: () => Date = () => new Date()): Promise<StagedTemplate> {
  return locked(async () => {
    const id = n.id!;
    const stateFile = path.join(cfg.dir, "state.json");
    const st = await readJson<State>(stateFile, emptyState());
    if (st.entries[id]?.upload && !(st.deleted ?? []).includes(id)) throw new ApiError("INVALID_REQUEST", "duplicate id", 409, "A template with this id is already staged.");
    if (n.partner) {
      const mine = Object.keys(st.entries).filter((x) => st.custom?.[x]?.partner === n.partner!.keyId && view(x, st)).length;
      if (mine >= n.partner.maxTemplates) throw new ApiError("INVALID_REQUEST", "partner template limit", 409, `You already have ${mine} templates, which is the limit. Delete one first.`);
    }
    const sha = createHash("sha256").update(n.video).digest("hex");
    const dest = path.join(cfg.dir, "uploads", id, sha + ".mp4");
    await fs.mkdir(path.dirname(dest), { recursive: true });
    const tmp = path.join(path.dirname(dest), ".tmp-" + process.pid + "-" + Date.now());
    await fs.writeFile(tmp, n.video, { mode: 0o600 });
    let facts: Facts;
    try { facts = await probe(tmp); } catch { await fs.rm(tmp, { force: true }); await dropEmpty(path.dirname(dest)); throw new ApiError("INVALID_REQUEST", "video not readable", 400, "The video could not be read. Use an H.264 MP4."); }
    if (!(facts.duration_s <= ADMIN_MAX_SECONDS + 0.0001)) { await fs.rm(tmp, { force: true }); await dropEmpty(path.dirname(dest)); throw new ApiError("INVALID_REQUEST", "too long", 400, `The video is longer than ${ADMIN_MAX_SECONDS} seconds.`); }
    await fs.rename(tmp, dest);
    const when = now().toISOString();
    const rights = n.partner ? { status: "partner_declared", reviewer: null, reviewed_on: null, basis: "the partner declared that it owns or is licensed to use this footage", evidence_ref: null, sha256: sha, declared_at: when } : blankRights();
    st.entries[id] = { upload: { original_name: n.originalName, size_bytes: n.video.length, sha256: sha, uploaded_at: when, facts }, validation: null, rights };
    st.custom = { ...(st.custom ?? {}), [id]: { id, title: n.title, description: n.description, category: n.category, faces: n.faces, slot_labels: n.slotLabels, created_at: when,
      ...(n.partner ? { partner: n.partner.keyId, approval: "pending" as const, rights_declared_at: when } : {}) } };
    st.deleted = (st.deleted ?? []).filter((x) => x !== id);
    await writeJsonAtomic(stateFile, st);
    await writeLocalApi(cfg.dir, st);
    const t = view(id, st)!;
    console.info(`admin_template_staged id=${id} faces=${n.faces}${n.partner ? " partner=" + n.partner.keyId : ""}`);
    return t;
  });
}

/** Soft delete (the dev admin's rule): the id is hidden and leaves the staged pair; the stored video is removed. Nothing in the bucket or in a published registry is touched. */
export function deleteStaged(cfg: AdminConfig, id: string): Promise<void> {
  return locked(async () => {
    if (!ADMIN_ID_RE.test(id)) throw NOT_FOUND();
    const stateFile = path.join(cfg.dir, "state.json");
    const st = await readJson<State>(stateFile, emptyState());
    const e = st.entries[id];
    if (!e?.upload || (st.deleted ?? []).includes(id)) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    if (SHA_RE.test(e.upload.sha256)) { await fs.rm(path.join(cfg.dir, "uploads", id, e.upload.sha256 + ".mp4"), { force: true }); await dropEmpty(path.join(cfg.dir, "uploads", id)); }
    e.upload = null; e.validation = null;
    st.deleted = [...(st.deleted ?? []), id];
    await writeJsonAtomic(stateFile, st);
    await writeLocalApi(cfg.dir, st);
    console.info(`admin_template_deleted id=${id}`);
  });
}

/** Sets how a TWO-PERSON staged template picks its faces (see lib/face_selection.ts). Takes effect at the next Publish; a template that is already live keeps its published settings until published again. */
export function setFaceSelection(cfg: AdminConfig, id: string, raw: unknown): Promise<StagedTemplate> {
  const sel = parseFaceSelection(raw);
  return locked(async () => {
    if (!ADMIN_ID_RE.test(id)) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    const stateFile = path.join(cfg.dir, "state.json");
    const st = await readJson<State>(stateFile, emptyState());
    const c = st.custom?.[id];
    if (!view(id, st) || !c) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    if (c.faces !== 2) throw bad("face selection belongs to a two-person template");
    if (sel.mode === "default") delete c.face_selection; else c.face_selection = sel;
    await writeJsonAtomic(stateFile, st);
    console.info(`admin_template_face_selection id=${id} mode=${sel.mode}`);
    return view(id, st)!;
  });
}

/** Sets WHO each photo slot of a staged TWO-PERSON template is, as the owner declares it (e.g. "Woman on the left" / "Man on the right"). The owner looks at the template and decides; nothing here guesses
 *  anyone's gender from a face. The labels are display text only (the worker never reads them). If the template is already live, its catalog entry is updated at once, so no re-Publish is needed. */
export function setSlotLabels(cfg: AdminConfig, id: string, raw: unknown): Promise<StagedTemplate> {
  const body = (raw && typeof raw === "object" ? raw : {}) as { slot_labels?: unknown };
  const sl = body.slot_labels;
  if (!Array.isArray(sl) || sl.length !== 2) throw bad("slot_labels must be two labels, [first photo, second photo]");
  const a = text(sl[0], 40), b = text(sl[1], 40);
  if (!a || !b) throw bad("each label must be 1 to 40 characters");
  if (a === b) throw bad("the two slot labels must differ");
  return locked(async () => {
    if (!ADMIN_ID_RE.test(id)) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    const stateFile = path.join(cfg.dir, "state.json");
    const st = await readJson<State>(stateFile, emptyState());
    const c = st.custom?.[id];
    if (!view(id, st) || !c) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    if (c.faces !== 2) throw bad("slot labels belong to a two-person template");
    c.slot_labels = [a, b];
    await writeJsonAtomic(stateFile, st);
    if (st.published?.[id]) {                                                              // live already: keep the public listing in step (the catalog is display data only)
      const catFile = path.join(cfg.dir, "published", "catalog.json");
      const cat = await readJson<{ _note?: string; templates?: Record<string, Record<string, unknown>> }>(catFile, {});
      if (cat.templates?.[id]) { cat.templates[id] = { ...cat.templates[id], slot_labels: [a, b] }; await writeJsonAtomic(catFile, cat); }
    }
    console.info(`admin_template_slot_labels id=${id}`);
    return view(id, st)!;
  });
}

/** Sets the render settings (mask, mask blur and padding, detector score, enhancer) of a staged template. They take effect at the next Publish. */
export function setRenderSettings(cfg: AdminConfig, id: string, raw: unknown): Promise<StagedTemplate> {
  const settings = parseRenderSettings(raw);
  return locked(async () => {
    if (!ADMIN_ID_RE.test(id)) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    const stateFile = path.join(cfg.dir, "state.json");
    const st = await readJson<State>(stateFile, emptyState());
    const c = st.custom?.[id];
    if (!view(id, st) || !c) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    if (settings.mask === "box" && settings.mask_blur === undefined && !settings.mask_padding && settings.detector_score === undefined && !settings.enhancer) delete c.render_settings; else c.render_settings = settings;
    await writeJsonAtomic(stateFile, st);
    console.info(`admin_template_render_settings id=${id} mask=${settings.mask} enhancer=${settings.enhancer ? settings.enhancer.blend : "off"}`);
    return view(id, st)!;
  });
}

/** Sets the PARTS of a staged template (see lib/segments.ts): 2 to 6 stretches of frames, each with its own face selection, mask and enhancer. `{ parts: [] }` removes them. They take effect at the next Publish. */
export function setSegments(cfg: AdminConfig, id: string, raw: unknown): Promise<StagedTemplate> {
  return locked(async () => {
    if (!ADMIN_ID_RE.test(id)) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    const stateFile = path.join(cfg.dir, "state.json");
    const st = await readJson<State>(stateFile, emptyState());
    const c = st.custom?.[id];
    if (!view(id, st) || !c) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    const parts = parseSegments(raw, c.faces);
    const frames = st.entries[id].upload!.facts.frames;
    if (parts && parts[parts.length - 1].start >= frames) throw bad(`the last part starts at frame ${parts[parts.length - 1].start} but the video has only ${frames} frames`);
    if (parts) c.segments = parts; else delete c.segments;
    const gone = pruneContact(c, parts ? parts.length : 0);                                  // a pack belongs to a part: it goes with the part
    await writeJsonAtomic(stateFile, st);
    await dropContactFiles(cfg.dir, id, st, gone);
    console.info(`admin_template_segments id=${id} parts=${parts ? parts.length : 0}`);
    return view(id, st)!;
  });
}

/** Drops the packs of parts that no longer exist (part > count); returns the dropped packs so their files can be deleted once the state is written. */
function pruneContact(c: CustomRec, count: number): ContactPack[] {
  if (!c.contact?.length) return [];
  const gone = c.contact.filter((p) => p.part > count);
  const kept = c.contact.filter((p) => p.part <= count);
  if (kept.length) c.contact = kept; else delete c.contact;
  return gone;
}

/** Deletes the matte files of dropped / replaced packs, unless another pack of this template still uses the same file. */
async function dropContactFiles(dir: string, id: string, st: State, gone: ContactPack[]) {
  const live = new Set((st.custom?.[id]?.contact ?? []).flatMap((p) => [p.matte_a.sha256, p.matte_b.sha256]));
  for (const p of gone) for (const r of [p.matte_a, p.matte_b]) if (!live.has(r.sha256)) await fs.rm(contactStoredPath(dir, id, r.sha256), { force: true });
  await dropEmpty(path.join(dir, "contact", id));
}

/** Saves (or removes) the CONTACT PROTECTION pack of one part of a two-person staged template (see lib/contact.ts and docs/CONTACT_PACK.md): two matte videos made offline, one per person. The files are
 *  checked against the template's size and frame rate here and against the part's frame count at Publish (the labelled copy decides the final count). It takes effect at the next Publish. */
export function setContact(cfg: AdminConfig, id: string, input: ContactInput, probe: Probe = ffprobeFacts(cfg.ffprobe)): Promise<StagedTemplate> {
  return locked(async () => {
    if (!ADMIN_ID_RE.test(id)) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    const stateFile = path.join(cfg.dir, "state.json");
    const st = await readJson<State>(stateFile, emptyState());
    const c = st.custom?.[id];
    if (!view(id, st) || !c) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    const old = (c.contact ?? []).filter((p) => p.part === input.part);
    if (input.remove) {
      if (!old.length) throw bad(`part ${input.part} has no contact protection`);
      c.contact = (c.contact ?? []).filter((p) => p.part !== input.part); if (!c.contact.length) delete c.contact;
      await writeJsonAtomic(stateFile, st);
      await dropContactFiles(cfg.dir, id, st, old);
      console.info(`admin_template_contact id=${id} part=${input.part} removed`);
      return view(id, st)!;
    }
    if (c.faces !== 2) throw bad("contact protection is for a two-person template");
    if (!c.segments?.length || input.part > c.segments.length) throw bad(`save the parts first: part ${input.part} does not exist (contact protection belongs to a part)`);
    const f = st.entries[id].upload!.facts;
    const dir = path.join(cfg.dir, "contact", id);
    await fs.mkdir(dir, { recursive: true });
    const recs: ContactPack["matte_a"][] = [];
    const written: string[] = [];
    try {
      for (const [who, data] of [["A", input.a], ["B", input.b]] as const) {
        const sha = createHash("sha256").update(data).digest("hex");
        const tmp = path.join(dir, `.upload-${process.pid}-${Date.now()}-${who}.mp4`);
        await fs.writeFile(tmp, data);
        let facts: Facts;
        try { facts = await probe(tmp); } catch { await fs.rm(tmp, { force: true }); throw bad(`matte ${who} could not be read as a video (ffprobe failed)`); }
        try { checkMatteFacts(who, facts, f); } catch (err) { await fs.rm(tmp, { force: true }); throw err; }
        const final = contactStoredPath(cfg.dir, id, sha);
        await fs.rename(tmp, final); written.push(final);
        recs.push({ sha256: sha, size_bytes: data.length, frames: facts.frames, width: facts.width, height: facts.height, fps: facts.fps });
      }
      if (recs[0].frames !== recs[1].frames) throw bad(`the two mattes differ in length (${recs[0].frames} and ${recs[1].frames} frames)`);
    } catch (err) {
      const keep = new Set((c.contact ?? []).flatMap((p) => [contactStoredPath(cfg.dir, id, p.matte_a.sha256), contactStoredPath(cfg.dir, id, p.matte_b.sha256)]));
      for (const w of written) if (!keep.has(w)) await fs.rm(w, { force: true });
      throw err;
    }
    c.contact = [...(c.contact ?? []).filter((p) => p.part !== input.part), { part: input.part, photo1: input.photo1, matte_a: recs[0], matte_b: recs[1], saved_at: new Date().toISOString() }].sort((x, y) => x.part - y.part);
    await writeJsonAtomic(stateFile, st);
    await dropContactFiles(cfg.dir, id, st, old);
    console.info(`admin_template_contact id=${id} part=${input.part} photo1=${input.photo1} frames=${recs[0].frames}`);
    return view(id, st)!;
  });
}
