// Per-template RENDER settings the owner chooses in the admin; Publish writes them into the registry entry the worker reads. Every field is optional: absent = the worker's unchanged default.
//   mask           "box" (default), "occlusion" (also keeps hands, hair and objects in front of the face; needs the xseg_1 model, which the worker image has) or "region" (box plus a face-region
//                  mask that leaves the lips out, so two faces can touch in a kiss without haze; needs the bisenet_resnet_34 model and a worker built on or after 2026-12-14, see lib/segments.ts)
//                  or "occlusion_many" (optional, never the default: FaceFusion's occluder "many" = xseg_1+xseg_2+xseg_3, for hands with MOTION BLUR across a face; it swaps less where only a strip of face shows;
//                  needs xseg_2 and xseg_3 in the worker image and ADMIN_WORKER_MANY_MASK=1 on this server, see lib/segments.ts)
//   mask_blur      FaceFusion --face-mask-blur, 0 to 1 in steps of 0.05 (default 0.3)
//   mask_padding   FaceFusion --face-mask-padding top, right, bottom, left, whole percents 0 to 100
//   detector_score FaceFusion --face-detector-score, 0.1 to 0.9 in steps of 0.05 (default 0.5; lower finds more turned faces and more false ones)
//   enhancer       FaceFusion's face enhancer after the swap: {model: "gfpgan_1.4", blend: 1..100} or null. A TWO-person template runs it in both passes (needs the new worker).
// The limits follow worker/templates.py (_parse_render_tuning, _parse_enhancer). Not yet seen on a GPU render.
import { ApiError } from "./errors";

export interface RenderSettings { mask: "box" | "occlusion" | "region" | "occlusion_many"; mask_blur?: number; mask_padding?: [number, number, number, number]; detector_score?: number; enhancer?: { model: "gfpgan_1.4"; blend: number } | null }
export const DEFAULT_RENDER: RenderSettings = { mask: "box" };

const bad = (why: string) => new ApiError("INVALID_REQUEST", why, 400, "The render settings are not valid: " + why);
const step05 = (v: unknown, lo: number, hi: number, name: string): number => {
  if (typeof v !== "number" || !(v >= lo - 1e-9 && v <= hi + 1e-9) || Math.abs(v * 20 - Math.round(v * 20)) > 1e-6) throw bad(`${name} must be a multiple of 0.05 from ${lo} to ${hi}`);
  return Math.round(v * 20) / 20;
};

export function parseRenderSettings(raw: unknown): RenderSettings {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw bad("a JSON object is required");
  const o = raw as Record<string, unknown>;
  for (const k of Object.keys(o)) if (!["mask", "mask_blur", "mask_padding", "detector_score", "enhancer"].includes(k)) throw bad("unexpected field " + k);
  const out: RenderSettings = { mask: "box" };
  if (o.mask !== undefined) { if (o.mask !== "box" && o.mask !== "occlusion" && o.mask !== "region" && o.mask !== "occlusion_many") throw bad('mask must be "box", "occlusion", "region" or "occlusion_many"'); out.mask = o.mask; }
  if (o.mask_blur != null) out.mask_blur = step05(o.mask_blur, 0, 1, "mask_blur");
  if (o.mask_padding != null) {
    const p = o.mask_padding;
    if (!Array.isArray(p) || p.length !== 4 || p.some((x) => typeof x !== "number" || !Number.isInteger(x) || x < 0 || x > 100)) throw bad("mask_padding must be four whole numbers from 0 to 100 (top, right, bottom, left)");
    out.mask_padding = p as [number, number, number, number];
  }
  if (o.detector_score != null) out.detector_score = step05(o.detector_score, 0.1, 0.9, "detector_score");
  if (o.enhancer != null) {
    const e = o.enhancer;
    if (typeof e !== "object" || Array.isArray(e) || Object.keys(e as object).some((k) => k !== "model" && k !== "blend")) throw bad("enhancer must be an object with only model and blend");
    const { model = "gfpgan_1.4", blend = 80 } = e as { model?: unknown; blend?: unknown };
    if (model !== "gfpgan_1.4") throw bad('enhancer model must be "gfpgan_1.4"');
    if (typeof blend !== "number" || !Number.isInteger(blend) || blend < 1 || blend > 100) throw bad("enhancer blend must be a whole number from 1 to 100");
    out.enhancer = { model, blend };
  }
  return out;
}

/** The registry fields for these settings (only what differs from the default; `mask` is always written). */
export function toRegistryFields(r: RenderSettings | undefined): Record<string, unknown> {
  const s = r ?? DEFAULT_RENDER;
  return { mask: s.mask, ...(s.mask_blur !== undefined ? { mask_blur: s.mask_blur } : {}), ...(s.mask_padding ? { mask_padding: s.mask_padding } : {}),
    ...(s.detector_score !== undefined ? { detector_score: s.detector_score } : {}), ...(s.enhancer ? { enhancer: s.enhancer } : {}) };
}

/** A two-person enhancer is new in the worker (an older one refuses the whole registry), so it is refused at Publish unless the owner has said the worker is new enough. */
export function requireNewWorkerForDuoEnhancer(r: RenderSettings | undefined, faces: 1 | 2, env: Record<string, string | undefined> = process.env): void {
  if (faces !== 2 || !r?.enhancer) return;
  if ((env.ADMIN_WORKER_FACE_SLOT_MODE ?? "").trim() !== "1")
    throw new ApiError("INVALID_REQUEST", "duo enhancer needs the new worker", 409, "Cannot publish: a face enhancer on a two-person template needs the worker image built on or after 2026-12-11. An older worker would refuse the whole registry. Deploy the new worker, then set ADMIN_WORKER_FACE_SLOT_MODE=1 on this server.");
}
