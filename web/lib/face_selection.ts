// How a TWO-PERSON template picks each person's face in the worker (the registry's `face_slots`). The owner chooses it per template in the admin; Publish writes it into the registry.
//   default   : no face_slots (the worker's own rule: reference tracking from frame 0, left person = photo 1, right person = photo 2).
//   position  : photo 1 on the LEFTMOST face and photo 2 on the RIGHTMOST face in every frame, no face matching. Best for clips where faces turn to the side.
//               Needs a worker built on or after 2026-12-10: an older worker refuses the whole registry because of the `mode` key (see requireFaceSlotWorker).
//   reference : reference tracking from a chosen frame with a chosen distance (what scripts/duo_face_tune.py recommends for some clips). Works on every worker.
// The values follow worker/config.py FaceSlot: reference_frame 0..100000, distance a multiple of 0.05 between 0.05 and 1 (FaceFusion 3.9.2 refuses anything else).
import { ApiError } from "./errors";

export type FaceSelection = { mode: "default" } | { mode: "position" } | { mode: "reference"; reference_frame: number; distance: number };
export type FaceSlotJson = Record<string, string | number>;

const bad = (why: string) => new ApiError("INVALID_REQUEST", why, 400, "The face selection is not valid: " + why);

export function parseFaceSelection(raw: unknown): FaceSelection {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw bad("a JSON object is required");
  const o = raw as Record<string, unknown>;
  const mode = o.mode;
  if (mode === "default" || mode === "position") {
    if (Object.keys(o).some((k) => k !== "mode")) throw bad(`mode "${mode}" takes no other fields`);
    return { mode };
  }
  if (mode === "reference") {
    if (Object.keys(o).some((k) => !["mode", "reference_frame", "distance"].includes(k))) throw bad("unexpected field");
    const f = o.reference_frame ?? 0, d = o.distance ?? 0.3;
    if (typeof f !== "number" || !Number.isInteger(f) || f < 0 || f > 100000) throw bad("reference_frame must be a whole number from 0 to 100000");
    if (typeof d !== "number" || !(d >= 0.05 && d <= 1) || Math.abs(d * 20 - Math.round(d * 20)) > 1e-6) throw bad("distance must be a multiple of 0.05 from 0.05 to 1");
    return { mode: "reference", reference_frame: f, distance: Math.round(d * 20) / 20 };
  }
  throw bad('mode must be "default", "position" or "reference"');
}

/** The registry's `face_slots` for a selection, or null for the default (the entry then carries no face_slots, exactly as before). */
export function toFaceSlots(sel: FaceSelection | undefined): FaceSlotJson[] | null {
  if (!sel || sel.mode === "default") return null;
  if (sel.mode === "position") return [{ mode: "position", order: "left-right" }, { mode: "position", order: "right-left" }];
  return [0, 1].map((position) => ({ order: "left-right", position, reference_frame: sel.reference_frame, distance: sel.distance }));
}

/** Position slots add the registry key `mode`, which a worker built before 2026-12-10 does not know: it would refuse the WHOLE registry and every template would stop rendering.
 *  So Publish refuses them unless the owner has said the worker is new enough (ADMIN_WORKER_FACE_SLOT_MODE=1). */
export function requireFaceSlotWorker(sel: FaceSelection | undefined, env: Record<string, string | undefined> = process.env): void {
  if (sel?.mode !== "position") return;
  if ((env.ADMIN_WORKER_FACE_SLOT_MODE ?? "").trim() !== "1")
    throw new ApiError("INVALID_REQUEST", "position selection needs the new worker", 409, "Cannot publish: left/right position selection needs the worker image built on or after 2026-12-10. An older worker would refuse the whole registry. Deploy the new worker, then set ADMIN_WORKER_FACE_SLOT_MODE=1 on this server.");
}
