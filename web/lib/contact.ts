// CONTACT PROTECTION of a part: two matte videos (one per person) made OFFLINE by scripts/contact_pack.py (see docs/CONTACT_PACK.md). White = "the swapped pixel may be used here", black = "keep
// the original pixel". For a close-up where two faces touch (a kiss) the worker renders each person on the ORIGINAL part clip and merges the two renders with these mattes (worker/contact.py), so the
// original lips and the overlapping border stay and each person's swap is independent. The owner uploads the pair for one part; Publish stores the files next to the template video and writes
// `contact` into that part of the registry entry. The worker refuses an entry whose part holds a `contact` it does not know, so Publish writes it only when the owner says the worker is new
// enough (ADMIN_WORKER_CONTACT=1).
import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";
import { ApiError } from "./errors";
import type { Facts, Probe } from "./admin_templates";
import { MAX_SEGMENTS, MIN_SEGMENT_FRAMES } from "./segments";

/** Same limit as worker/template_sync.py MAX_TEMPLATE_BYTES: the worker refuses a bigger file. */
export const MAX_CONTACT_BYTES = 100 * 1024 * 1024;
export type ContactPhoto1 = "A" | "B";
export interface ContactFileRec { sha256: string; size_bytes: number; frames: number; width: number; height: number; fps: number }
export interface ContactPack { part: number; photo1: ContactPhoto1; matte_a: ContactFileRec; matte_b: ContactFileRec; saved_at: string }
export interface ContactSummary { part: number; photo1: ContactPhoto1; frames: number }
export type ContactInput = { part: number; remove: true } | { part: number; remove: false; photo1: ContactPhoto1; a: Buffer; b: Buffer };

const bad = (why: string, status = 400) => new ApiError("INVALID_REQUEST", why, status, "Contact protection is not valid: " + why);
const sha256 = (b: Buffer) => createHash("sha256").update(b).digest("hex");
const isMp4 = (b: Buffer) => b.length >= 12 && b.subarray(4, 8).toString("latin1") === "ftyp";
const parsePart = (v: unknown): number => {
  const n = typeof v === "string" && /^\d{1,2}$/.test(v.trim()) ? Number(v) : v;
  if (typeof n !== "number" || !Number.isInteger(n) || n < 1 || n > MAX_SEGMENTS) throw bad(`part must be a whole number from 1 to ${MAX_SEGMENTS}`);
  return n;
};

/** The multipart form of POST /v1/admin/templates/<id>/contact. Fields: part (1-based), photo1 ("A" or "B"), matte_a and matte_b (the two MP4 files). */
export async function parseContactForm(fd: FormData): Promise<ContactInput> {
  const seen = new Set<string>(); const f: Record<string, string> = {}; const files: Record<string, Buffer> = {};
  for (const [name, value] of fd.entries()) {
    if (seen.has(name) || !["part", "photo1", "matte_a", "matte_b"].includes(name)) throw bad("unexpected or repeated field");
    seen.add(name);
    if (typeof value === "string") { if (name.startsWith("matte")) throw bad(`${name} must be a file`); f[name] = value; }
    else { if (!name.startsWith("matte")) throw bad("a file where text was expected"); if (value.size > MAX_CONTACT_BYTES) throw bad(`${name} is larger than ${MAX_CONTACT_BYTES / 1048576} MB`); files[name] = Buffer.from(await value.arrayBuffer()); }
  }
  const part = parsePart(f.part);
  if (f.photo1 !== "A" && f.photo1 !== "B") throw bad('photo1 must be "A" (the person on the left at the anchor frame) or "B"');
  for (const k of ["matte_a", "matte_b"]) {
    const b = files[k];
    if (!b || b.length === 0) throw bad(`${k} is required`);
    if (!isMp4(b)) throw bad(`${k} is not an MP4`);
  }
  if (sha256(files.matte_a) === sha256(files.matte_b)) throw bad("the two mattes must be different files");
  return { part, remove: false, photo1: f.photo1, a: files.matte_a, b: files.matte_b };
}

/** The JSON body that removes a part's pack: { "part": 2, "remove": true }. */
export function parseContactRemove(raw: unknown): ContactInput {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw bad("a JSON object is required");
  const o = raw as Record<string, unknown>;
  for (const k of Object.keys(o)) if (k !== "part" && k !== "remove") throw bad("unexpected field " + k);
  if (o.remove !== true) throw bad('send { "part": N, "remove": true } to remove a pack, or a multipart form to save one');
  return { part: parsePart(o.part), remove: true };
}

/** What the admin shows for the saved packs (never the files). */
export const summarize = (packs: ContactPack[] | undefined): ContactSummary[] | undefined =>
  packs?.length ? packs.map((p) => ({ part: p.part, photo1: p.photo1, frames: p.matte_a.frames })) : undefined;

/** Checks a matte video's facts against the template (same size and frame rate, a usable length) before it is saved. */
export function checkMatteFacts(who: "A" | "B", f: Facts, template: { width: number; height: number; fps: number }): void {
  if (f.width !== template.width || f.height !== template.height) throw bad(`matte ${who} is ${f.width}x${f.height} but the template is ${template.width}x${template.height}`);
  if (Math.abs(f.fps - template.fps) > 0.01) throw bad(`matte ${who} runs at ${f.fps} fps but the template runs at ${template.fps} fps`);
  if (f.frames < MIN_SEGMENT_FRAMES) throw bad(`matte ${who} has only ${f.frames} frames`);
}

/** The matte file's name in the bucket (the worker's file-name rule: letters, digits, _ . - and at most 100 characters). */
export const contactFileName = (id: string, part: number, who: "a" | "b", sha: string) => `${id}-c${part}${who}-${sha.slice(0, 12)}.mp4`;
export const contactStoredPath = (dir: string, id: string, sha: string) => path.join(dir, "contact", id, sha + ".mp4");

/** Packs and the matte files are new in the worker. An older worker refuses a registry entry whose part holds a key it does not know, so Publish refuses to write `contact` until the owner has said the
 *  worker is new enough (ADMIN_WORKER_CONTACT=1). */
export function requireNewWorkerForContact(packs: ContactPack[] | undefined, env: Record<string, string | undefined> = process.env): void {
  if (!packs?.length) return;
  if ((env.ADMIN_WORKER_CONTACT ?? "").trim() !== "1")
    throw new ApiError("INVALID_REQUEST", "contact protection needs the new worker", 409, "Cannot publish: contact protection needs the worker image that carries it. An older worker would refuse the whole registry over the unknown key. Set ADMIN_WORKER_CONTACT=1 on the server once the new worker image is live on the endpoint, or remove the contact protection from the parts.");
}

export interface ContactFileToStore { file: string; data: Buffer }

/** At Publish: checks every saved pack against the labelled template and the final parts, puts `contact` into the matching part of `segments` (registry shape) and returns the files to upload.
 *  A pack must have exactly one frame per frame of its part (the merge stops at the shortest input) and the template's size. */
export async function attachContact(dir: string, id: string, packs: ContactPack[], segments: Array<Record<string, unknown>> | null, facts: Facts, probe: Probe): Promise<ContactFileToStore[]> {
  if (!segments?.length) throw bad("contact protection belongs to a part, but this template has no parts: add the parts again or remove the contact protection", 409);
  const out: ContactFileToStore[] = [];
  const seen = new Set<string>();
  for (const pack of [...packs].sort((x, y) => x.part - y.part)) {
    const seg = segments[pack.part - 1];
    if (!seg) throw bad(`contact protection is saved for part ${pack.part}, but the template has only ${segments.length} parts: save it again for an existing part`, 409);
    const slots = seg.face_slots as Array<Record<string, unknown>> | undefined;
    if (slots?.some((x) => x.mode === "position") && slots.some((x) => x.mode !== "position"))           // "position + tight reference for photo 2" (lib/face_selection.ts)
      throw bad(`part ${pack.part} has contact protection, and a contact part renders each person on the ORIGINAL clip, where the tight reference for photo 2 would also match the other person's original face. Use plain left/right position for this part, or remove its contact protection`, 409);
    const want = Number(seg.end) - Number(seg.start);
    const entry: Record<string, unknown> = { photo1: pack.photo1 };
    for (const [who, rec] of [["a", pack.matte_a], ["b", pack.matte_b]] as const) {
      const stored = contactStoredPath(dir, id, rec.sha256);
      const data = await fs.readFile(stored).catch(() => null);
      if (!data || sha256(data) !== rec.sha256) throw bad(`the saved matte ${who.toUpperCase()} of part ${pack.part} is missing or changed: upload the pack again`, 409);
      const f = await probe(stored).catch(() => null);
      if (!f) throw bad(`the saved matte ${who.toUpperCase()} of part ${pack.part} cannot be read`, 409);
      if (f.width !== facts.width || f.height !== facts.height) throw bad(`matte ${who.toUpperCase()} of part ${pack.part} is ${f.width}x${f.height} but the labelled template is ${facts.width}x${facts.height}`, 409);
      if (f.frames !== want) throw bad(`matte ${who.toUpperCase()} of part ${pack.part} has ${f.frames} frames but the part has ${want} (frames ${seg.start} to ${Number(seg.end) - 1}). Upload the pack again for the current parts.`, 409);
      const file = contactFileName(id, pack.part, who, rec.sha256);
      entry[`matte_${who}`] = { file, sha256: rec.sha256 };
      if (!seen.has(file)) { seen.add(file); out.push({ file, data }); }
    }
    seg.contact = entry;
  }
  return out;
}
