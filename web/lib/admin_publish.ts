// OWNER-ONLY one-click PUBLISH for the production admin: turns a staged template into a live one in a single call.
//   1. bakes the visible AI label into the video (one ffmpeg encode, same placement rule as worker/prep_template.py: bottom-right, 35% of the width, 3% margin),
//   2. adds the template to the registry (the file the worker AND the API read) and to the catalog (display data the API lists),
//   3. uploads the labelled video and then the registry (LAST, so the registry never points at a missing file) to the bucket the worker reads (templates/<file>, templates/registry.json),
//   4. only after a successful upload writes <ADMIN_TEMPLATES_DIR>/published/{registry,catalog}.json, which the API serves (point TEMPLATE_REGISTRY_PATH / CATALOG_PATH there).
// It never deletes anything and never removes another template from the registry: the bucket's current registry is the base, this id is added or replaced.
// Not checked here (unlike scripts/publish_template.py): the face-detector validation. The owner decides by looking at the template.
import { createHash } from "node:crypto";
import { spawn } from "node:child_process";
import { promises as fs } from "node:fs";
import path from "node:path";
import { ApiError } from "./errors";
import { ADMIN_ID_RE, ADMIN_MAX_SECONDS, emptyState, ffprobeFacts, locked, readJson, writeJsonAtomic, type AdminConfig, type Facts, type Probe, type State } from "./admin_templates";
import { requireFaceSlotWorker, toFaceSlots } from "./face_selection";
import { requireNewWorkerForDuoEnhancer, toRegistryFields } from "./render_settings";
import { requireNewWorkerForManyMask, requireNewWorkerForSegments, toRegistrySegments } from "./segments";
import { attachContact, requireNewWorkerForContact, type ContactFileToStore } from "./contact";
import { S3Storage } from "./storage_s3";
import { s3RegionFromEnv } from "./runtime";

const MAX_FRAME_DRIFT = 10;
export const REGISTRY_KEY = "templates/registry.json";
export type Region = [number, number, number, number];

/** What publishing needs from a bucket. */
export interface PublishStore { get(key: string): Promise<Buffer | null>; put(key: string, data: Buffer): Promise<void> }
export type Bake = (src: string, dst: string, labelPng: string, region: Region) => Promise<void>;

export interface PublishResult { id: string; file: string; sha256: string; registry_sha256: string; label_region: Region; uploaded: boolean }

const sha256 = (b: Buffer) => createHash("sha256").update(b).digest("hex");
const bad = (why: string, status = 400) => new ApiError("INVALID_REQUEST", why, status, "Cannot publish: " + why);

export function pngSize(head: Buffer): [number, number] {
  if (head.length < 24 || head.subarray(0, 8).toString("latin1") !== "\x89PNG\r\n\x1a\n" || head.subarray(12, 16).toString("latin1") !== "IHDR") throw new Error("not a PNG file");
  return [head.readUInt32BE(16), head.readUInt32BE(20)];
}

/** (x, y, w, h) of the label: bottom-right, width = fraction of the frame (even, at least 96 px), inside the frame. Same rule as worker/prep_template.py plan_label. */
export function planLabel(width: number, height: number, pngW: number, pngH: number, fraction = 0.35, marginFraction = 0.03): Region {
  const w = Math.max(96, Math.round(width * fraction / 2) * 2);
  if (w > 0.6 * width) throw new Error(`frame too small for a legible label (${width} px wide)`);
  const h = Math.round(w * pngH / pngW / 2) * 2;
  const m = Math.round(width * marginFraction);
  const x = width - w - m, y = height - h - m;
  if (x < 0 || y < 0 || h < 8) throw new Error(`label does not fit in a ${width}x${height} frame`);
  return [x, y, w, h];
}

/** ffmpeg: one H.264 encode with the label overlaid (audio copied). `veryfast` keeps it quick on a small server; quality stays high (CRF 12). */
export function ffmpegBake(cmd: string, timeoutMs = 600_000): Bake {
  const run = (src: string, dst: string, labelPng: string, [x, y, w, h]: Region, timing: string[]) => new Promise<void>((resolve, reject) => {
    const graph = `[1:v]scale=${w}:${h}:flags=lanczos[l];[0:v][l]overlay=${x}:${y}:format=auto[v]`;
    // `timing` makes the labelled copy a CONSTANT frame rate that starts at time 0 (a source that starts late, e.g. at 0.083 s, gets its first frame held, as every later decoder does anyway).
    // Keeping the odd timing instead made the worker's decoders see 2 frames more than the registry said, and the output check and the label check then disagreed.
    const p = spawn(cmd, ["-v", "error", "-y", "-i", src, "-i", labelPng, "-filter_complex", graph, "-map", "[v]", "-map", "0:a?", ...timing, "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "copy", "-f", "mp4", dst],
      { stdio: ["ignore", "ignore", "ignore"] });
    let done = false;
    const finish = (fn: () => void) => { if (!done) { done = true; clearTimeout(t); fn(); } };
    const t = setTimeout(() => { p.kill("SIGKILL"); finish(() => reject(new Error("ffmpeg timeout"))); }, timeoutMs);
    p.on("error", () => finish(() => reject(new Error("ffmpeg not available"))));
    p.on("close", (code) => finish(() => (code === 0 ? resolve() : reject(new Error("ffmpeg failed")))));
  });
  // `-fps_mode` exists from ffmpeg 5.1; older builds only know `-vsync`. Try the new flag first, then the old one.
  return async (src, dst, labelPng, region) => {
    try { await run(src, dst, labelPng, region, ["-fps_mode", "cfr"]); }
    catch (e) { if ((e as Error).message === "ffmpeg not available" || (e as Error).message === "ffmpeg timeout") throw e; await run(src, dst, labelPng, region, ["-vsync", "1"]); }
  };
}

/** The bucket from the S3_* settings, or null when they are not all set (publishing then stops before the upload and says so). */
export function storeFromEnv(env: Record<string, string | undefined> = process.env): PublishStore | null {
  const { S3_ENDPOINT: endpoint, S3_BUCKET: bucket, S3_ACCESS_KEY_ID: accessKeyId, S3_SECRET_ACCESS_KEY: secretAccessKey } = env;
  if (!endpoint || !bucket || !accessKeyId || !secretAccessKey) return null;
  const s3 = new S3Storage({ endpoint, bucket, accessKeyId, secretAccessKey, region: s3RegionFromEnv(env) });
  return { get: (k) => s3.getBytes(k), put: (k, d) => s3.putBytes(k, d) };
}

interface RegEntry { id: string; [k: string]: unknown }
const parseRegistry = (b: Buffer | null): RegEntry[] => {
  if (!b) return [];
  try { const j = JSON.parse(b.toString("utf8")); if (!Array.isArray(j.templates)) throw new Error("no templates list"); return j.templates as RegEntry[]; }
  catch { throw new ApiError("SERVICE_UNAVAILABLE", "bucket registry unreadable", 502, "The registry in the bucket could not be read, so nothing was changed."); }
};

/** `previewBase`: https URL prefix where the labelled template files are publicly readable (default: TEMPLATE_PREVIEW_BASE_URL). The catalog's `preview_url` becomes `<previewBase>/<file>`, so an app can play the template. */
export interface PublishDeps { probe?: Probe; bake?: Bake; store?: PublishStore | null; now?: () => Date; previewBase?: string }

export function previewBaseFromEnv(env: Record<string, string | undefined> = process.env): string | undefined {
  const v = (env.TEMPLATE_PREVIEW_BASE_URL ?? "").trim().replace(/\/+$/, "");
  return /^https:\/\/[^\s?#]+$/.test(v) ? v : undefined;                    // anything that is not a plain https URL is ignored (the catalog refuses a non-https preview)
}

export function publishTemplate(cfg: AdminConfig, id: string, deps: PublishDeps = {}): Promise<PublishResult> {
  const probe = deps.probe ?? ffprobeFacts(cfg.ffprobe);
  const bake = deps.bake ?? ffmpegBake(cfg.ffmpeg ?? "ffmpeg");
  const store = deps.store === undefined ? storeFromEnv() : deps.store;
  const now = deps.now ?? (() => new Date());
  const previewBase = deps.previewBase ?? previewBaseFromEnv();
  return locked(async () => {
    if (!ADMIN_ID_RE.test(id)) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    const stateFile = path.join(cfg.dir, "state.json");
    const st = await readJson<State>(stateFile, emptyState());
    const e = st.entries[id], c = st.custom?.[id];
    if (!e?.upload || !c || (st.deleted ?? []).includes(id)) throw new ApiError("NOT_FOUND", "no such staged template", 404, "No such template.");
    const up = e.upload;
    requireFaceSlotWorker(c.faces === 2 ? c.face_selection : undefined);
    requireNewWorkerForDuoEnhancer(c.render_settings, c.faces);
    requireNewWorkerForSegments(c.segments, c.render_settings, c.faces);
    requireNewWorkerForManyMask(c.segments, c.render_settings);
    requireNewWorkerForContact(c.contact);
    if (!(up.facts.duration_s <= ADMIN_MAX_SECONDS + 0.0001)) throw bad(`the video is longer than ${ADMIN_MAX_SECONDS} seconds`);
    const srcFile = path.join(cfg.dir, "uploads", id, up.sha256 + ".mp4");
    const src = await fs.readFile(srcFile).catch(() => null);
    if (!src || sha256(src) !== up.sha256) throw bad("the stored video is missing or changed", 409);

    const labelPath = cfg.labelPng ?? path.resolve(/*turbopackIgnore: true*/ process.cwd(), "..", "worker", "assets", "ai_label.png");
    const png = await fs.readFile(/*turbopackIgnore: true*/ labelPath).catch(() => null);
    if (!png) throw new ApiError("INTERNAL", "label missing", 500, "The AI label image was not found on the server (set ADMIN_LABEL_PNG, default ../worker/assets/ai_label.png).");
    let region: Region;
    try { region = planLabel(up.facts.width, up.facts.height, ...pngSize(png)); } catch (err) { throw bad((err as Error).message); }

    const pubDir = path.join(cfg.dir, "published");
    const tmp = path.join(pubDir, "templates", `.bake-${process.pid}-${Date.now()}.mp4`);
    await fs.mkdir(path.dirname(tmp), { recursive: true });
    let baked: Buffer; let facts: Facts; let segments: Array<Record<string, unknown>> | null = null; let contactFiles: ContactFileToStore[] = [];
    try {
      try { await bake(srcFile, tmp, labelPath, region); facts = await probe(tmp); }
      catch { throw new ApiError("INTERNAL", "bake failed", 500, "The AI label could not be added to the video (is ffmpeg installed on the server?)."); }
      // Size must match exactly. The frame count may differ by up to 5 (a source with a start offset can lose its first frame); the registry records the labelled copy's own count.
      if (facts.width !== up.facts.width || facts.height !== up.facts.height || Math.abs(facts.frames - up.facts.frames) > MAX_FRAME_DRIFT) throw new ApiError("INTERNAL", "bake mismatch", 500, `The labelled video differs from the original (original ${up.facts.width}x${up.facts.height}, ${up.facts.frames} frames; labelled ${facts.width}x${facts.height}, ${facts.frames} frames), so nothing was published. Re-export the video with a constant 30 fps and try again.`);
      segments = c.segments?.length ? toRegistrySegments(c.segments, facts.frames, c.faces) : null;     // checked against the LABELLED copy's frame count; refused here, before anything is written
      if (c.contact?.length) contactFiles = await attachContact(cfg.dir, id, c.contact, segments, facts, probe);      // each pack is checked against the labelled copy and the final parts; adds `contact` to its part
      baked = await fs.readFile(tmp);
    } catch (err) { await fs.rm(tmp, { force: true }); throw err; }
    const bsha = sha256(baked);
    const file = `${id}-${bsha.slice(0, 12)}.mp4`;
    const finalPath = path.join(pubDir, "templates", file);
    await fs.rename(tmp, finalPath);
    for (const cf of contactFiles) await fs.writeFile(path.join(pubDir, "templates", cf.file), cf.data);

    const entry: RegEntry = { id, file, sha256: bsha, frames: facts.frames, fps: facts.fps, width: facts.width, height: facts.height, ...toRegistryFields(c.render_settings), faces: c.faces, active: true, label_region: region,
      ...(c.faces === 2 && toFaceSlots(c.face_selection) ? { face_slots: toFaceSlots(c.face_selection) } : {}), ...(segments ? { segments } : {}),
      source_sha256: up.sha256, note: `Published by the production admin. Source file sha256 ${up.sha256.slice(0, 16)}.` };
    const regFile = path.join(pubDir, "registry.json"), catFile = path.join(pubDir, "catalog.json");
    const base = parseRegistry(store ? await store.get(REGISTRY_KEY) : (await fs.readFile(regFile).catch(() => null)));    // the bucket's registry is the truth the worker reads
    const templates = [...base.filter((t) => t.id !== id), entry].sort((a, b) => (a.id < b.id ? -1 : 1));
    const registry = Buffer.from(JSON.stringify({ _note: "Production registry written by the production admin.", templates }, null, 2) + "\n");
    const regSha = sha256(registry);

    if (store) {
      await store.put(`templates/${file}`, baked);
      for (const cf of contactFiles) await store.put(`templates/${cf.file}`, cf.data);          // the matte files BEFORE the registry that points at them
      await store.put(REGISTRY_KEY, registry);                                                  // LAST
      const back = await store.get(REGISTRY_KEY);
      if (!back || sha256(back) !== regSha) throw new ApiError("SERVICE_UNAVAILABLE", "readback mismatch", 502, "The registry read back from the bucket differs, so the template is not live yet. Try again.");
    }

    const cat = await readJson<{ _note?: string; templates: Record<string, unknown> }>(catFile, { templates: {} });
    const prev = cat.templates[id] as { preview_url?: string | null; sort?: number } | undefined;
    const preview_url = previewBase ? `${previewBase}/${file}` : prev?.preview_url ?? null;
    cat.templates[id] = { title: c.title, description: c.description, ...(c.category ? { category: c.category } : {}), ...(preview_url ? { preview_url } : {}), ...(c.partner ? { partner: c.partner } : {}), ...(c.faces === 2 ? { slot_labels: c.slot_labels ?? ["Person on the left", "Person on the right"] } : {}), sort: 1000 };
    await writeJsonAtomic(regFile, JSON.parse(registry.toString("utf8")));
    await writeJsonAtomic(catFile, { _note: "Production catalog written by the production admin.", templates: cat.templates });
    st.published = { ...(st.published ?? {}), [id]: { file, sha256: bsha, source_sha256: up.sha256, at: now().toISOString() } };
    if (c.partner) { c.approval = "approved"; delete c.reject_reason; }                       // publishing a partner's template IS the approval
    await writeJsonAtomic(stateFile, st);
    console.info(`admin_template_published id=${id} uploaded=${!!store}`);
    return { id, file, sha256: bsha, registry_sha256: regSha, label_region: region, uploaded: !!store };
  });
}

export interface UnpublishResult { id: string; registry_sha256: string; remaining: number; uploaded: boolean }

/** OWNER-ONLY "Remove from live": takes ONE template out of the live registry (the bucket's copy first when there is a bucket, then the local file) and out of the catalog, and clears its "published" mark.
 *  It deletes NO video file (a job that is rendering right now keeps working) and touches no other template. It refuses to remove the last live template, because a worker with an empty registry refuses to start.
 *  The staged copy (if the owner still has one) is left as it is; Publish puts the template back. */
export function unpublishTemplate(cfg: AdminConfig, id: string, deps: { store?: PublishStore | null } = {}): Promise<UnpublishResult> {
  const store = deps.store === undefined ? storeFromEnv() : deps.store;
  return locked(async () => {
    const notLive = () => new ApiError("NOT_FOUND", "not live", 404, "That template is not live.");
    if (!ADMIN_ID_RE.test(id)) throw notLive();
    const pubDir = path.join(cfg.dir, "published"), regFile = path.join(pubDir, "registry.json"), catFile = path.join(pubDir, "catalog.json"), stateFile = path.join(cfg.dir, "state.json");
    const base = parseRegistry(store ? await store.get(REGISTRY_KEY) : (await fs.readFile(regFile).catch(() => null)));
    const cat = await readJson<{ _note?: string; templates: Record<string, unknown> }>(catFile, { templates: {} });
    const inReg = base.some((t) => t.id === id), inCat = Object.prototype.hasOwnProperty.call(cat.templates, id);
    if (!inReg && !inCat) throw notLive();
    const templates = base.filter((t) => t.id !== id);
    if (inReg && templates.length === 0) throw new ApiError("INVALID_REQUEST", "last live template", 409, "Cannot remove the last live template: the worker needs at least one. Publish another one first.");
    const registry = Buffer.from(JSON.stringify({ _note: "Production registry written by the production admin.", templates }, null, 2) + "\n");
    const regSha = sha256(registry);
    if (store) {
      await store.put(REGISTRY_KEY, registry);
      const back = await store.get(REGISTRY_KEY);
      if (!back || sha256(back) !== regSha) throw new ApiError("SERVICE_UNAVAILABLE", "readback mismatch", 502, "The registry read back from the bucket differs, so nothing was removed here. Try again.");
    }
    await writeJsonAtomic(regFile, JSON.parse(registry.toString("utf8")));
    delete cat.templates[id];
    await writeJsonAtomic(catFile, { _note: "Production catalog written by the production admin.", templates: cat.templates });
    const st = await readJson<State>(stateFile, emptyState());
    if (st.published && id in st.published) { delete st.published[id]; await writeJsonAtomic(stateFile, st); }
    console.info(`admin_template_unpublished id=${id} uploaded=${!!store}`);
    return { id, registry_sha256: regSha, remaining: templates.length, uploaded: !!store };
  });
}
