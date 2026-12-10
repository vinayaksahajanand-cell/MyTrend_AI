// OWNER-ONLY management of PARTNER API KEYS ("API users"): create (the secret is shown ONCE), list, revoke. Same file and format as scripts/partner-key.mjs and lib/partner_keys.ts:
// PARTNER_KEYS_PATH holds only the SHA-256 of each secret; the verifier re-reads the file when it changes, so a new key works and a revoked key stops at once, without a restart.
// This is NOT account creation for end users (those sign up through Supabase Auth). Fails closed: no PARTNER_KEYS_PATH = the routes answer 404 like an unknown path.
import { createHash, randomBytes } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";
import { CATEGORY_RE } from "./catalog";
import { ApiError } from "./errors";
import type { PartnerKeyRecord } from "./partner_keys";

type Env = Record<string, string | undefined>;
export const partnerFileFromEnv = (env: Env = process.env): string | null => { const p = (env.PARTNER_KEYS_PATH ?? "").trim(); return p ? path.resolve(p) : null; };
export interface PartnerView { id: string; name: string; status: "active" | "revoked"; created: string; expires: string | null; categories: string[] | null }
const view = (k: PartnerKeyRecord): PartnerView => ({ id: k.id, name: k.name, status: k.status, created: k.created, expires: k.expires ?? null, categories: k.categories?.length ? k.categories : null });   // never the hash
const bad = (why: string) => new ApiError("INVALID_REQUEST", why, 400, "The request is not valid: " + why);
const NOT_FOUND = () => new ApiError("NOT_FOUND", "no such key", 404, "No such key.");

let chain: Promise<unknown> = Promise.resolve();
function locked<T>(fn: () => Promise<T>): Promise<T> { const run = chain.then(fn, fn); chain = run.catch(() => undefined); return run; }
async function load(file: string): Promise<{ keys: PartnerKeyRecord[]; [k: string]: unknown }> {
  try { const d = JSON.parse(await fs.readFile(file, "utf8")); return { ...d, keys: Array.isArray(d?.keys) ? d.keys : [] }; }
  catch (e) { if ((e as NodeJS.ErrnoException).code === "ENOENT") return { keys: [] }; throw e; }
}
async function save(file: string, doc: unknown) {
  await fs.mkdir(path.dirname(file), { recursive: true });
  const tmp = file + ".tmp-" + process.pid + "-" + Date.now();
  await fs.writeFile(tmp, JSON.stringify(doc, null, 2) + "\n", { mode: 0o600 });
  await fs.rename(tmp, file);
}
export function requirePartnerFile(file: string | null): string { if (!file) throw NOT_FOUND(); return file; }

export async function listPartners(file: string): Promise<PartnerView[]> { return (await load(file)).keys.map(view); }

export function createPartner(file: string, input: { name?: unknown; expires?: unknown; categories?: unknown }, now: () => Date = () => new Date()): Promise<{ key: string; partner: PartnerView }> {
  return locked(async () => {
    const name = typeof input.name === "string" ? input.name.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, 80) : "";
    if (!name) throw bad("name is required (at most 80 characters)");
    let expires: string | null = null;
    if (input.expires !== undefined && input.expires !== null && input.expires !== "") {
      const t = typeof input.expires === "string" ? Date.parse(input.expires) : NaN;
      if (Number.isNaN(t)) throw bad("expires must be a date like 2027-12-31");
      if (t <= now().getTime()) throw bad("expires must be in the future");
      expires = new Date(t).toISOString();
    }
    let categories: string[] | null = null;
    if (input.categories !== undefined && input.categories !== null && input.categories !== "") {
      const raw = Array.isArray(input.categories) ? input.categories : typeof input.categories === "string" ? input.categories.split(",") : null;
      if (!raw) throw bad("categories must be a list like [\"romance_kissing\"]");
      const slugs = [...new Set(raw.map((c) => typeof c === "string" ? c.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40).replace(/_+$/, "") : ""))];
      if (slugs.some((c) => !CATEGORY_RE.test(c))) throw bad("every category must be lowercase letters, digits and _");
      categories = slugs.length ? slugs : null;
    }
    const doc = await load(file);
    let id = randomBytes(4).toString("hex");
    while (doc.keys.some((k) => k.id === id)) id = randomBytes(4).toString("hex");
    const secret = randomBytes(24).toString("hex");
    const rec: PartnerKeyRecord = { id, name, hash: createHash("sha256").update(secret).digest("hex"), status: "active", created: now().toISOString(), expires, categories };
    doc.keys.push(rec);
    await save(file, doc);
    console.info(`admin_partner_created id=${id}`);
    return { key: `mtk_${id}_${secret}`, partner: view(rec) };
  });
}

export function revokePartner(file: string, id: string): Promise<PartnerView> {
  return locked(async () => {
    if (!/^[a-f0-9]{8}$/.test(id)) throw NOT_FOUND();
    const doc = await load(file); const k = doc.keys.find((x) => x.id === id);
    if (!k) throw NOT_FOUND();
    k.status = "revoked";
    await save(file, doc);
    console.info(`admin_partner_revoked id=${id}`);
    return view(k);
  });
}
