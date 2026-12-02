// Upload validation. PORT of worker/validation.py + the Limits of worker/config.py (test/parity.test.ts runs both implementations on the same byte vectors).
// No imaging library: magic bytes, size and dimensions are read straight from the JPEG/PNG headers; truncated files are refused. Face presence is NOT checked here
// (it needs the GPU-side detector; the worker reports NO_FACE / NO_FACE_2).
import { ApiError } from "./errors";

export const LIMITS = {
  maxImageBytes: 10 * 1024 * 1024,   // image maximum: 10 MB
  minSidePx: 256,                    // image dimensions: 256-4096 px per side
  maxSidePx: 4096,
  maxActivePerUser: 2,               // queued + processing jobs per user
  maxBodyBytes: 25 * 1024 * 1024,    // two 10 MB photos + multipart overhead (API-level, not in the worker)
} as const;

const PNG_SIG = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const SOF = new Set([0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf]);

function jpegSize(d: Buffer): [number, number, number] {
  if (d[0] !== 0xff || d[1] !== 0xd8) throw new ApiError("BAD_IMAGE", "no JPEG start marker");
  let i = 2;
  const n = d.length;
  while (i + 4 <= n) {
    if (d[i] !== 0xff) throw new ApiError("BAD_IMAGE", "bad JPEG marker structure");
    while (i < n && d[i] === 0xff) i++;                       // fill bytes
    if (i >= n) break;
    const marker = d[i]; i++;
    if (marker === 0xd8 || marker === 0x01 || (marker >= 0xd0 && marker <= 0xd7)) continue;
    if (marker === 0xd9) break;
    if (i + 2 > n) break;
    const seg = d.readUInt16BE(i);
    if (seg < 2) throw new ApiError("BAD_IMAGE", "bad JPEG segment length");
    if (SOF.has(marker)) {
      if (i + 7 > n) break;
      return [d.readUInt16BE(i + 5), d.readUInt16BE(i + 3), i];   // [width, height, position of the main frame header]
    }
    if (marker === 0xda) break;                                // start of scan before any frame header
    i += seg;
  }
  throw new ApiError("BAD_IMAGE", "no JPEG frame header");
}

function pngSize(d: Buffer): [number, number] {
  if (d.length < 33 || !d.subarray(0, 8).equals(PNG_SIG) || d.subarray(12, 16).toString("latin1") !== "IHDR" || d.readUInt32BE(8) !== 13) {
    throw new ApiError("BAD_IMAGE", "bad PNG header");
  }
  return [d.readUInt32BE(16), d.readUInt32BE(20)];
}

/** (kind, width, height) decided from the BYTES, never from a file name. */
export function sniffImage(d: Buffer): ["jpeg" | "png", number, number] {
  if (d[0] === 0xff && d[1] === 0xd8) {
    const [w, h, sof] = jpegSize(d);
    // A properly terminated JPEG has an end-of-image marker AFTER its main frame header; data after it is allowed (real photos carry trailers).
    if (d.lastIndexOf(Buffer.from([0xff, 0xd9])) <= sof) throw new ApiError("BAD_IMAGE", "JPEG is truncated");
    return ["jpeg", w, h];
  }
  if (d.length >= 8 && d.subarray(0, 8).equals(PNG_SIG)) {
    const [w, h] = pngSize(d);
    if (d.lastIndexOf(Buffer.from("IEND", "latin1")) <= 24) throw new ApiError("BAD_IMAGE", "PNG is truncated");
    return ["png", w, h];
  }
  throw new ApiError("UNSUPPORTED_TYPE", "not JPEG or PNG");
}

export function validateImage(data: Buffer): ["jpeg" | "png", number, number] {
  if (!Buffer.isBuffer(data) || data.length === 0) throw new ApiError("BAD_IMAGE", "empty upload");
  if (data.length > LIMITS.maxImageBytes) throw new ApiError("IMAGE_TOO_LARGE", `${data.length} bytes`);
  const [kind, w, h] = sniffImage(data);
  if (!(w >= LIMITS.minSidePx && w <= LIMITS.maxSidePx && h >= LIMITS.minSidePx && h <= LIMITS.maxSidePx)) throw new ApiError("IMAGE_DIMENSIONS", `${w}x${h}`);
  return [kind, w, h];
}

export function extensionFor(kind: "jpeg" | "png"): "jpg" | "png" {
  return kind === "jpeg" ? "jpg" : "png";
}
