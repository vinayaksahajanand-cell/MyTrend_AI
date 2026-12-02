// Test helpers: real signed tokens, synthetic images (never faces), multipart requests, and a Runtime with injected fakes.
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { deflateSync } from "node:zlib";
import { SignJWT } from "jose";
import { createVerifier } from "../lib/auth";
import { Catalog } from "../lib/catalog";
import { MemoryJobStore, type MemoryOptions } from "../lib/db";
import { setRuntimeForTests, type Runtime } from "../lib/runtime";
import { LocalStorage } from "../lib/storage";

export const TEST_SECRET = "unit-test-only-secret-not-for-any-real-use-0123456789";   // 53 chars; used ONLY by these tests
export const ISSUER = "https://test.invalid/auth/v1";
export const AUDIENCE = "authenticated";
export const FIXTURES = path.resolve(__dirname, "fixtures");
export const BASE = "http://api.test";

export async function mint(sub: string | null, claims: Record<string, unknown> = {}, o: { secret?: string; exp?: string | number; iss?: string; aud?: string; alg?: string } = {}) {
  let j = new SignJWT({ role: "authenticated", ...claims }).setProtectedHeader({ alg: o.alg ?? "HS256" }).setIssuedAt().setIssuer(o.iss ?? ISSUER).setAudience(o.aud ?? AUDIENCE).setExpirationTime(o.exp ?? "1h");
  if (sub !== null) j = j.setSubject(sub);
  return j.sign(new TextEncoder().encode(o.secret ?? TEST_SECRET));
}

// ---- synthetic images (a gradient; no face data)
const crcTable = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc32 = (b: Buffer) => { let c = 0xffffffff; for (const x of b) c = crcTable[(c ^ x) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
export function png(seed = 0, w = 300, h = 300): Buffer {
  const rows: Buffer[] = [];
  for (let y = 0; y < h; y++) { const r = Buffer.alloc(1 + w * 3); for (let x = 0; x < w * 3; x++) r[1 + x] = (x + y + seed) & 255; rows.push(r); }
  const chunk = (t: string, d: Buffer) => { const len = Buffer.alloc(4); len.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc32(td)); return Buffer.concat([len, td, c]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", ihdr), chunk("IDAT", deflateSync(Buffer.concat(rows))), chunk("IEND", Buffer.alloc(0))]);
}
export function jpeg(w = 400, h = 400, pad = 0, seed = 0): Buffer {
  const app = Buffer.concat([Buffer.from([0xff, 0xe0, 0, 16]), Buffer.from("JFIF\0\x01\x01\0\0\x01\0\x01\0\0", "latin1")]);
  const sof = Buffer.alloc(13); sof[0] = 0xff; sof[1] = 0xc0; sof.writeUInt16BE(11, 2); sof[4] = 8; sof.writeUInt16BE(h, 5); sof.writeUInt16BE(w, 7); sof[9] = 1; sof[10] = 1; sof[11] = 0x11; sof[12] = 0;
  return Buffer.concat([Buffer.from([0xff, 0xd8]), app, sof, Buffer.alloc(pad, seed), Buffer.from([0xff, 0xd9])]);
}

export interface Fields { template_id?: string; age_confirmed?: string; age_confirmed_2?: string }
export function form(fields: Fields, files: { photo?: Buffer; photo_2?: Buffer } = {}, extra: [string, string | Buffer][] = []): FormData {
  const fd = new FormData();
  for (const [k, v] of Object.entries(fields)) fd.append(k, v as string);
  for (const [k, v] of Object.entries(files)) if (v !== undefined) fd.append(k, new Blob([new Uint8Array(v)], { type: "image/png" }), k + ".bin");
  for (const [k, v] of extra) { if (typeof v === "string") fd.append(k, v); else fd.append(k, new Blob([new Uint8Array(v)]), "x.bin"); }
  return fd;
}

export type Handler = (req: Request, ctx?: { params?: Promise<Record<string, string>> }) => Promise<Response>;
export async function call(handler: Handler, method: string, p: string, o: { token?: string | null; body?: BodyInit | null; headers?: Record<string, string>; params?: Record<string, string> } = {}) {
  const headers: Record<string, string> = { ...(o.headers ?? {}) };
  if (o.token) headers.authorization = "Bearer " + o.token;
  const init: RequestInit & { duplex?: "half" } = { method, headers, body: o.body ?? undefined };
  if (o.body instanceof ReadableStream) init.duplex = "half";
  const res = await handler(new Request(BASE + p, init), { params: Promise.resolve(o.params ?? {}) });
  const text = await res.text();
  let body: any = text;
  try { body = JSON.parse(text); } catch { /* not json */ }
  return { status: res.status, body, headers: res.headers, text };
}

export interface TestEnv { rt: Runtime; store: MemoryJobStore; storage: LocalStorage; dir: string; cleanup: () => void }
export function makeEnv(o: { memory?: MemoryOptions; cors?: string[]; install?: boolean } = {}): TestEnv {
  const dir = mkdtempSync(path.join(tmpdir(), "mytrend-web-"));
  const storage = new LocalStorage(path.join(dir, "storage"), BASE, TEST_SECRET);
  const store = new MemoryJobStore(o.memory);
  const rt: Runtime = {
    store, storage, localStorage: storage, verify: createVerifier({ issuer: ISSUER, audience: AUDIENCE, secret: TEST_SECRET }),
    catalog: new Catalog(path.join(FIXTURES, "registry.json"), path.join(FIXTURES, "catalog.json")), corsOrigins: o.cors ?? [], videoLinkTtlSeconds: 600,
  };
  if (o.install !== false) setRuntimeForTests(rt);
  return { rt, store, storage, dir, cleanup: () => { setRuntimeForTests(null); rmSync(dir, { recursive: true, force: true }); } };
}
