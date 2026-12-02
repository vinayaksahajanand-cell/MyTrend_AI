// Runs the whole app flow against the MOCK or the REAL local API and checks every step (synthetic images only, no faces). Node 20+ (Node 22.18+ runs .ts files directly).
//
//   node examples/demo.ts                                   # mock or real API on http://localhost:8787
//   API_BASE_URL=http://localhost:9000 MYTREND_TOKEN=<token> node examples/demo.ts
//
// Switching between the mock and the real API is ONLY configuration: API_BASE_URL (where) and MYTREND_TOKEN (who). The mock accepts any token; the real API needs a signed one
// (`npm run token` in web/). The JavaScript copy of this file (demo.mjs) is generated from it: `npm run build:examples` in web/.
import { deflateSync } from "node:zlib";
import { MytrendApiError, MytrendClient, describeError } from "./mytrend_client.ts";

const crcTable = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc32 = (buf: Buffer) => { let c = 0xffffffff; for (const b of buf) c = crcTable[(c ^ b) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
function pngBlob(seed: number, w = 300, h = 300): Blob {                      // a valid synthetic PNG (a gradient), never a face
  const rows: Buffer[] = [];
  for (let y = 0; y < h; y++) { const r = Buffer.alloc(1 + w * 3); for (let x = 0; x < w * 3; x++) r[1 + x] = (x + y + seed) & 255; rows.push(r); }
  const chunk = (t: string, d: Buffer) => { const len = Buffer.alloc(4); len.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc32(td)); return Buffer.concat([len, td, c]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  const bytes = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", ihdr), chunk("IDAT", deflateSync(Buffer.concat(rows))), chunk("IEND", Buffer.alloc(0))]);
  return new Blob([new Uint8Array(bytes)], { type: "image/png" });
}

const baseUrl = process.argv[2] || process.env.API_BASE_URL || "http://localhost:8787";
const token = process.env.MYTREND_TOKEN || "demo-user-token-" + process.pid;     // any value works on the mock
const api = new MytrendClient({ baseUrl, getToken: () => token });
let failures = 0;
const check = (label: string, ok: boolean) => { console.log((ok ? "PASS  " : "FAIL  ") + label); if (!ok) failures++; };
console.log(`API_BASE_URL = ${baseUrl}`);

const templates = await api.listTemplates();
const solo = templates.find((t) => t.faces === 1)!, duo = templates.find((t) => t.faces === 2)!;
check("template list has a one-person and a two-person template", !!solo && !!duo);
check("a two-person template names its two people in photo order", duo.slot_labels?.length === 2 && api.slotsFor(duo).map((s) => s.field).join() === "photo,photo_2");

const one = await api.createJob({ templateId: solo.id, photo: pngBlob(1), ageConfirmed: true });
check("one-person job created (202, created=true, queued)", one.created && !one.reusedExisting && one.job.state === "queued");
const again = await api.createJob({ templateId: solo.id, photo: pngBlob(1), ageConfirmed: true });
check("the same request again returns the SAME job (200, created=false)", !again.created && again.reusedExisting && again.job.job_id === one.job.job_id);
const states: string[] = [];
const done = await api.waitForJob(one.job.job_id, { pollMs: 300, onUpdate: (j) => { if (states.at(-1) !== j.state) states.push(j.state); } });
check("polling reaches completed through queued/processing", done.state === "completed" && done.progress === 100 && states.at(-1) === "completed");
const link = await api.getVideoLink(one.job.job_id);
const video = await fetch(link.download_url);
check("the video link works and serves an MP4", video.ok && (await video.arrayBuffer()).byteLength > 1000 && link.content_type === "video/mp4");

const two = await api.createJob({ templateId: duo.id, photo: pngBlob(2), photo2: pngBlob(3), ageConfirmed: true, ageConfirmed2: true });
check("two-person job created with two photos and two confirmations", two.created && two.job.template_id === duo.id);

for (const [label, args, code, action] of [
  ["18+ not ticked -> AGE_NOT_CONFIRMED", { templateId: solo.id, photo: pngBlob(4), ageConfirmed: false }, "AGE_NOT_CONFIRMED", "confirm_age"],
  ["two-person template with the same photo twice -> SAME_PHOTO", { templateId: duo.id, photo: pngBlob(5), photo2: pngBlob(5), ageConfirmed: true, ageConfirmed2: true }, "SAME_PHOTO", "retake_photo"],
  ["two-person template without the second 18+ tick -> AGE_NOT_CONFIRMED", { templateId: duo.id, photo: pngBlob(6), photo2: pngBlob(7), ageConfirmed: true, ageConfirmed2: false }, "AGE_NOT_CONFIRMED", "confirm_age"],
  ["unknown template -> UNKNOWN_TEMPLATE", { templateId: "nope", photo: pngBlob(8), ageConfirmed: true }, "UNKNOWN_TEMPLATE", "choose_template"],
] as const) {
  try { await api.createJob({ ...args }); check(label, false); }
  catch (e) { check(label + ` (app action: ${describeError(e).action})`, e instanceof MytrendApiError && e.code === code && e.userCanFix && !!e.requestId !== undefined && describeError(e).action === action); }
}

const all: string[] = [];
for await (const j of api.listAllJobs(1)) all.push(j.job_id);                  // pages of one: walks the whole history
check("history lists my jobs newest first, page by page", all.length >= 2 && all.includes(one.job.job_id) && all.indexOf(two.job.job_id) < all.indexOf(one.job.job_id));
console.log(failures === 0 ? "\nDEMO OK" : `\n${failures} check(s) failed`);
process.exit(failures === 0 ? 0 : 1);
