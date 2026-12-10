// Device limit for the OWNER admin login: the owner token only works from the first N devices (default 4) that use it.
// A "device" is a random id the admin page makes once and keeps in that browser (header X-Mytrend-Device). The server stores only the SHA-256 of each id (never the id),
// in <ADMIN_TEMPLATES_DIR>/admin_devices.json. The check runs AFTER the token is verified, so nobody without the token can fill or probe the slots.
// HONEST LIMIT: the id is chosen by the client, so this limits convenience and accidental sharing of the token; it is NOT a replacement for keeping the token secret.
// Someone who has the token AND can read a registered browser's storage could reuse that id. Recovery if locked out: delete admin_devices.json on the server.
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { ApiError } from "./errors";

export const DEVICE_HEADER = "x-mytrend-device";
export const DEVICE_NAME_HEADER = "x-mytrend-device-name";
export const DEFAULT_MAX_DEVICES = 4;
const DEVICE_RE = /^[A-Za-z0-9_-]{16,64}$/;
const NAME_RE = /[^A-Za-z0-9 ._()-]/g;
const TOUCH_EVERY_MS = 60_000;                       // last_seen is rewritten at most once a minute per device

export interface DeviceRec { h: string; label: string; first_seen: string; last_seen: string }
interface DeviceFile { schema_version: 1; devices: DeviceRec[] }
export interface DeviceView { id: string; label: string; first_seen: string; last_seen: string; current: boolean }

const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const fileOf = (dir: string) => path.join(dir, "admin_devices.json");
const denied = (msg: string) => new ApiError("UNAUTHENTICATED", "admin device refused", 403, msg);

/** ADMIN_MAX_DEVICES: unset = 4, "0" = limit off, a bad value falls back to 4 (never silently off). */
export function maxDevicesFromEnv(env: Record<string, string | undefined> = process.env): number {
  const raw = (env.ADMIN_MAX_DEVICES ?? "").trim();
  if (!raw) return DEFAULT_MAX_DEVICES;
  return /^\d{1,3}$/.test(raw) ? Number(raw) : DEFAULT_MAX_DEVICES;
}

function load(dir: string): DeviceFile {
  const f = fileOf(dir);
  if (!existsSync(f)) return { schema_version: 1, devices: [] };
  try {
    const j = JSON.parse(readFileSync(f, "utf8"));
    if (j && Array.isArray(j.devices)) return { schema_version: 1, devices: j.devices.filter((d: DeviceRec) => d && /^[0-9a-f]{64}$/.test(d.h)) };
  } catch { /* fall through */ }
  throw new ApiError("SERVICE_UNAVAILABLE", "admin_devices.json unreadable");        // fail closed: a damaged file must not open every slot
}
function save(dir: string, d: DeviceFile): void {
  mkdirSync(dir, { recursive: true });
  const f = fileOf(dir), tmp = f + ".tmp";
  writeFileSync(tmp, JSON.stringify(d, null, 2));
  renameSync(tmp, f);
}
const deviceId = (req: Request): string => {
  const id = (req.headers.get(DEVICE_HEADER) ?? "").trim();
  if (!DEVICE_RE.test(id)) throw denied("This admin login needs a registered device. Use the admin page so it can register this device.");
  return id;
};

/** Registers the calling device if there is a free slot, else refuses. Call only AFTER the owner token was verified. */
export function checkAdminDevice(req: Request, dir: string, max: number, now: Date = new Date()): void {
  if (!(max > 0)) return;
  const h = sha(deviceId(req));
  const data = load(dir);
  const known = data.devices.find((d) => d.h === h);
  const stamp = now.toISOString();
  if (known) {
    if (now.getTime() - Date.parse(known.last_seen) >= TOUCH_EVERY_MS) { known.last_seen = stamp; save(dir, data); }
    return;
  }
  if (data.devices.length >= max) {
    console.warn("admin_device_limit");
    throw denied(`This admin login is already used on ${max} devices. Remove one from a registered device first.`);
  }
  const label = (req.headers.get(DEVICE_NAME_HEADER) ?? "").replace(NAME_RE, "").trim().slice(0, 40) || "device " + (data.devices.length + 1);
  data.devices.push({ h, label, first_seen: stamp, last_seen: stamp });
  save(dir, data);
}

export function listDevices(req: Request, dir: string): DeviceView[] {
  const me = sha(deviceId(req));
  return load(dir).devices.map((d) => ({ id: d.h.slice(0, 12), label: d.label, first_seen: d.first_seen, last_seen: d.last_seen, current: d.h === me }));
}
/** Frees a slot. The device you are using cannot remove itself (that would be a mistake that looks like a lockout). */
export function removeDevice(req: Request, dir: string, id: string): void {
  if (!/^[0-9a-f]{12}$/.test(id)) throw new ApiError("NOT_FOUND", "bad device id", 404, "No such device.");
  const me = sha(deviceId(req));
  const data = load(dir);
  const i = data.devices.findIndex((d) => d.h.startsWith(id));
  if (i < 0) throw new ApiError("NOT_FOUND", "no such device", 404, "No such device.");
  if (data.devices[i].h === me) throw new ApiError("INVALID_REQUEST", "cannot remove the current device", 400, "You cannot remove the device you are using.");
  data.devices.splice(i, 1);
  save(dir, data);
}
