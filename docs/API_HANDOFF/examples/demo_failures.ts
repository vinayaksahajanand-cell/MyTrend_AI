// Shows what the app receives when a job FAILS, so you can build the error screens. Works against the MOCK and against the REAL local API (they share the test templates below). Node 20+.
//
//   node examples/demo_failures.ts                      # API_BASE_URL (default http://localhost:8787) and MYTREND_TOKEN as for demo.ts
//
// The test templates (always fail, development only): mock_fail_no_face -> NO_FACE (category photo), mock_fail_duo -> NO_FACE_2 (the SECOND photo, category photo),
// mock_fail_service -> a service-side error (category service). On the real local API they come from DEV_SIMULATE_FAILURES in web/.env.local.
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
const token = process.env.MYTREND_TOKEN || "demo-user-token-" + process.pid;
const api = new MytrendClient({ baseUrl, getToken: () => token });
let failures = 0;
const check = (label: string, ok: boolean) => { console.log((ok ? "PASS  " : "FAIL  ") + label); if (!ok) failures++; };
console.log(`API_BASE_URL = ${baseUrl}`);

const templates = await api.listTemplates();
const cases = [
  { id: "mock_fail_no_face", category: "photo", text: "clear face in your photo", duo: false },
  { id: "mock_fail_duo", category: "photo", text: "second photo", duo: true },
  { id: "mock_fail_service", category: "service", text: "couldn't create your video", duo: false },
];
let seed = 100;
for (const c of cases) {
  const t = templates.find((x) => x.id === c.id);
  if (!t) { check(`${c.id} is in the template list (development catalog)`, false); continue; }
  const { job } = await api.createJob({ templateId: t.id, photo: pngBlob(seed++), ...(c.duo ? { photo2: pngBlob(seed++), ageConfirmed2: true } : {}), ageConfirmed: true });
  const done = await api.waitForJob(job.job_id, { pollMs: 300 });
  console.log(`      ${c.id}: state=${done.state} category=${done.category} can_retry=${done.can_retry}\n      message: ${done.message}`);
  check(`${c.id}: the job FAILS with category ${c.category} and the worker's own message`, done.state === "failed" && done.category === c.category && done.message.includes(c.text) && done.can_retry === true);
  const e = await api.getVideoLink(job.job_id).catch((x) => x);
  check(`${c.id}: a failed job has no video (409 JOB_NOT_COMPLETED, app action: ${describeError(e).action})`, e instanceof MytrendApiError && e.status === 409 && e.code === "JOB_NOT_COMPLETED");
}
console.log(failures === 0 ? "\nFAILURE DEMO OK" : `\n${failures} check(s) failed`);
process.exit(failures === 0 ? 0 : 1);
