#!/usr/bin/env node
// Partner API key manager (local owner tool). The key file holds only SHA-256 hashes; the secret is printed ONCE when created.
//   node scripts/partner-key.mjs create --name "Acme app" [--expires 2027-12-31] [--file ../out/partner_keys.json]
//   node scripts/partner-key.mjs list   [--file ...]
//   node scripts/partner-key.mjs revoke --id <8 hex> [--file ...]
// Then start the API with PARTNER_KEYS_PATH=<that file>. Nothing here contacts a network.
import { createHash, randomBytes } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2); const cmd = args[0];
const opt = (k, d) => { const i = args.indexOf("--" + k); return i >= 0 ? args[i + 1] : d; };
const file = path.resolve(opt("file", path.join(here, "..", "..", "out", "partner_keys.json")));
const load = () => (existsSync(file) ? JSON.parse(readFileSync(file, "utf8")) : { keys: [] });
const save = (d) => { mkdirSync(path.dirname(file), { recursive: true }); const tmp = file + ".tmp"; writeFileSync(tmp, JSON.stringify(d, null, 2)); renameSync(tmp, file); };
const sha = (s) => createHash("sha256").update(s).digest("hex");

if (cmd === "create") {
  const name = (opt("name", "") || "").trim().slice(0, 80);
  if (!name) { console.error("--name is required"); process.exit(2); }
  const exp = opt("expires", null);
  if (exp && Number.isNaN(Date.parse(exp))) { console.error("--expires must be a date like 2027-12-31"); process.exit(2); }
  const d = load(); const id = randomBytes(4).toString("hex"); const secret = randomBytes(24).toString("hex");
  d.keys.push({ id, name, hash: sha(secret), status: "active", created: new Date().toISOString(), expires: exp ? new Date(exp).toISOString() : null });
  save(d);
  console.log(`Created key "${name}" (id ${id}). Copy it NOW, it is not stored and cannot be shown again:\n\n  mtk_${id}_${secret}\n`);
  console.log(`Send it as  Authorization: Bearer <key>  together with  X-Mytrend-End-User: <your user id>.`);
} else if (cmd === "list") {
  for (const k of load().keys) console.log(`${k.id}  ${k.status.padEnd(7)}  ${k.name}  created ${k.created}${k.expires ? "  expires " + k.expires : ""}`);
} else if (cmd === "revoke") {
  const d = load(); const k = d.keys.find((x) => x.id === opt("id", ""));
  if (!k) { console.error("no such key id"); process.exit(2); }
  k.status = "revoked"; save(d); console.log(`Revoked ${k.id} (${k.name}). It stops working on the next request.`);
} else { console.error("usage: partner-key.mjs create|list|revoke"); process.exit(2); }
