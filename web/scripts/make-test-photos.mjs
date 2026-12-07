// Writes two SYNTHETIC test images (colour gradients, no face, no person) for trying the API with Postman or another REST client.
//   node scripts/make-test-photos.mjs [output-folder]        default: ../out/test-photos  (git-ignored)
// 300 x 300 PNG, well inside the API's limits (JPEG or PNG, at most 10 MB, 256 to 4096 pixels per side). They are DIFFERENT images (a two-person template refuses identical photos).
// The mock and the local simulated API accept them. A real GPU worker needs a real front-facing adult face: use a photo of someone who has agreed, never these.
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { deflateSync } from "node:zlib";

const out = path.resolve(process.argv[2] ?? path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "out", "test-photos"));
const crcTable = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc32 = (b) => { let c = 0xffffffff; for (const x of b) c = crcTable[(c ^ x) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
function png(seed, w = 300, h = 300) {
  const rows = [];
  for (let y = 0; y < h; y++) { const r = Buffer.alloc(1 + w * 3); for (let x = 0; x < w * 3; x++) r[1 + x] = (x + y + seed) & 255; rows.push(r); }
  const chunk = (t, d) => { const len = Buffer.alloc(4); len.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc32(td)); return Buffer.concat([len, td, c]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", ihdr), chunk("IDAT", deflateSync(Buffer.concat(rows))), chunk("IEND", Buffer.alloc(0))]);
}
mkdirSync(out, { recursive: true });
for (const [name, seed] of [["test_photo_1.png", 11], ["test_photo_2.png", 93]]) { writeFileSync(path.join(out, name), png(seed)); console.log("wrote " + path.join(out, name)); }
