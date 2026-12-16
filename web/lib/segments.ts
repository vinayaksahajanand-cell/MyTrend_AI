// PARTS ("segments") of a template: the owner splits one template into 2 to 6 stretches of frames and gives each stretch its own face selection, mask and enhancer. Publish writes them into the
// registry entry's `segments` list, which the worker (built on or after 2026-12-14) renders part by part and joins into ONE video. Why: one setting cannot suit a whole clip. In HUG the people
// change sides and kiss, so the front-facing part needs "tuned reference + occlusion mask" while the turned and kiss part needs "left/right position + region mask" (box + face regions, no lips).
//
// What the owner stores is each part's START frame; a part ends where the next one starts and the LAST part ends at the template's last frame. That frame count is only known after the label is
// baked at Publish (the labelled copy may differ by a few frames), so the end of the last part is never stored: Publish fills it in from the labelled copy and checks every part against it.
// The limits follow worker/config.py (MAX_SEGMENTS, MIN_SEGMENT_FRAMES) and worker/templates.py (_parse_segments).
import { ApiError } from "./errors";
import { parseFaceSelection, toFaceSlots, usesPositionSlot, type FaceSelection, type FaceSlotJson } from "./face_selection";
import type { RenderSettings } from "./render_settings";

export const MAX_SEGMENTS = 6;
export const MIN_SEGMENT_FRAMES = 6;
export type SegmentMask = "box" | "occlusion" | "region" | "occlusion_many";
export interface SegmentPart { start: number; mask: SegmentMask; face_selection?: FaceSelection; enhancer: { model: "gfpgan_1.4"; blend: number } | null }

const bad = (why: string) => new ApiError("INVALID_REQUEST", why, 400, "The parts are not valid: " + why);

/** The owner's input: `{ parts: [...] }`; `{ parts: [] }` (or null) removes the parts. Returns null for "no parts". `faces` is the template's person count: a one-person template's parts carry no face selection. */
export function parseSegments(raw: unknown, faces: 1 | 2): SegmentPart[] | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw bad("a JSON object is required");
  const o = raw as Record<string, unknown>;
  for (const k of Object.keys(o)) if (k !== "parts") throw bad("unexpected field " + k);
  if (o.parts == null || (Array.isArray(o.parts) && o.parts.length === 0)) return null;
  if (!Array.isArray(o.parts) || o.parts.length < 2 || o.parts.length > MAX_SEGMENTS) throw bad(`a template has 2 to ${MAX_SEGMENTS} parts (or none)`);
  const out: SegmentPart[] = [];
  let prev = -1;
  o.parts.forEach((p, i) => {
    const n = i + 1;
    if (!p || typeof p !== "object" || Array.isArray(p)) throw bad(`part ${n} must be an object`);
    const q = p as Record<string, unknown>;
    for (const k of Object.keys(q)) if (!["start", "mask", "face_selection", "enhancer"].includes(k)) throw bad(`part ${n}: unexpected field ${k}`);
    const start = q.start;
    if (typeof start !== "number" || !Number.isInteger(start) || start < 0 || start > 100000) throw bad(`part ${n}: start must be a whole frame number`);
    if (i === 0 && start !== 0) throw bad("the first part must start at frame 0");
    if (start <= prev) throw bad(`part ${n} must start after part ${i}`);
    if (i > 0 && start - prev < MIN_SEGMENT_FRAMES) throw bad(`part ${i} is shorter than ${MIN_SEGMENT_FRAMES} frames`);
    prev = start;
    const mask = q.mask ?? "box";
    if (mask !== "box" && mask !== "occlusion" && mask !== "region" && mask !== "occlusion_many") throw bad(`part ${n}: mask must be "box", "occlusion", "region" or "occlusion_many"`);
    let face_selection: FaceSelection | undefined;
    if (q.face_selection != null) {
      if (faces !== 2) throw bad(`part ${n}: a one-person template has no face selection`);
      face_selection = parseFaceSelection(q.face_selection);
    } else if (faces === 2) face_selection = { mode: "default" };
    let enhancer: SegmentPart["enhancer"] = null;
    if (q.enhancer != null) {
      const e = q.enhancer;
      if (typeof e !== "object" || Array.isArray(e) || Object.keys(e as object).some((k) => k !== "model" && k !== "blend")) throw bad(`part ${n}: enhancer must be an object with only model and blend`);
      const { model = "gfpgan_1.4", blend = 50 } = e as { model?: unknown; blend?: unknown };
      if (model !== "gfpgan_1.4") throw bad(`part ${n}: enhancer model must be "gfpgan_1.4"`);
      if (typeof blend !== "number" || !Number.isInteger(blend) || blend < 1 || blend > 100) throw bad(`part ${n}: enhancer blend must be a whole number from 1 to 100`);
      enhancer = { model, blend };
    }
    out.push({ start, mask, ...(face_selection ? { face_selection } : {}), enhancer });
  });
  return out;
}

/** Checks the parts against the labelled copy's real frame count (every part must be at least MIN_SEGMENT_FRAMES long, the last one included), then returns the registry's `segments`. */
export function toRegistrySegments(parts: SegmentPart[], frames: number, faces: 1 | 2): Array<Record<string, unknown>> {
  return parts.map((p, i) => {
    const end = i + 1 < parts.length ? parts[i + 1].start : frames;
    if (end - p.start < MIN_SEGMENT_FRAMES) throw new ApiError("INVALID_REQUEST", "part too short", 400, `Cannot publish: part ${i + 1} would be ${Math.max(0, end - p.start)} frames long (the video has ${frames} frames). Each part needs at least ${MIN_SEGMENT_FRAMES}. Change the start frames of the parts and publish again.`);
    const slots: FaceSlotJson[] | null = faces === 2 ? (toFaceSlots(p.face_selection) ?? [{ order: "left-right", position: 0 }, { order: "left-right", position: 1 }]) : null;
    return { start: p.start, end, mask: p.mask, ...(slots ? { face_slots: slots } : {}), enhancer: p.enhancer };
  });
}

/** Parts and the region mask are new in the worker. An older worker ignores `segments` (it would render the whole clip with one setting and the owner would not notice) and refuses the WHOLE registry
 *  over a top-level mask it does not know. So Publish refuses both until the owner has said the worker is new enough (ADMIN_WORKER_SEGMENTS=1). Position selection and a two-person enhancer inside a part
 *  are held to the same rules as on the whole template (ADMIN_WORKER_FACE_SLOT_MODE=1). */
export function requireNewWorkerForSegments(parts: SegmentPart[] | undefined, render: RenderSettings | undefined, faces: 1 | 2, env: Record<string, string | undefined> = process.env): void {
  const usesParts = !!parts?.length, usesRegion = render?.mask === "region";
  if (!usesParts && !usesRegion) return;
  if ((env.ADMIN_WORKER_SEGMENTS ?? "").trim() !== "1")
    throw new ApiError("INVALID_REQUEST", "parts and region mask need the new worker", 409, "Cannot publish: parts and the region mask need the worker image built on or after 2026-12-14. An older worker would ignore the parts or refuse the whole registry. Deploy the new worker image, then set ADMIN_WORKER_SEGMENTS=1 on this server and restart it.");
  if (faces === 2 && parts?.some((p) => usesPositionSlot(p.face_selection) || p.enhancer) && (env.ADMIN_WORKER_FACE_SLOT_MODE ?? "").trim() !== "1")
    throw new ApiError("INVALID_REQUEST", "position or enhancer in a part needs the new worker", 409, "Cannot publish: left/right position and the face enhancer on a two-person template need the worker image built on or after 2026-12-11. Set ADMIN_WORKER_FACE_SLOT_MODE=1 once the worker is deployed.");
}

/** The "occlusion_many" mask (FaceFusion's occluder "many": xseg_1+xseg_2+xseg_3) is new in the worker AND needs two more model files (xseg_2, xseg_3) in the worker image. An older worker refuses the WHOLE registry
 *  over a mask it does not know, and a new worker without the two models refuses to claim jobs. So Publish refuses it, on the template or on any part, until the owner has said the worker image has it (ADMIN_WORKER_MANY_MASK=1).
 *  A part also needs the parts rule above (ADMIN_WORKER_SEGMENTS=1). Off by default: nothing changes for a template that does not use it. */
export function requireNewWorkerForManyMask(parts: SegmentPart[] | undefined, render: RenderSettings | undefined, env: Record<string, string | undefined> = process.env): void {
  if (render?.mask !== "occlusion_many" && !parts?.some((p) => p.mask === "occlusion_many")) return;
  if ((env.ADMIN_WORKER_MANY_MASK ?? "").trim() !== "1")
    throw new ApiError("INVALID_REQUEST", "the many occlusion mask needs the new worker", 409, "Cannot publish: the \"Occlusion: many\" mask needs a worker image that carries the xseg_2 and xseg_3 models (and the 2026-12-16 code). An older worker would refuse the whole registry, and a worker without the models would stop taking jobs. Deploy that image, then set ADMIN_WORKER_MANY_MASK=1 on this server and restart it.");
}
