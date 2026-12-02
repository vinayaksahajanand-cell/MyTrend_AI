// Copies the contract (docs/API_HANDOFF/openapi.yaml, the source of truth) into web/openapi/ so a container that ships only web/ can serve GET /v1/openapi.yaml.
// usage: node scripts/sync-openapi.mjs [--check]   (--check exits 1 when the copy is stale; test/docs.test.ts does the same check)
import { copyFileSync, mkdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const src = path.resolve(here, "..", "..", "docs", "API_HANDOFF", "openapi.yaml");
const dst = path.resolve(here, "..", "openapi", "openapi.yaml");
if (process.argv.includes("--check")) {
  let same = false;
  try { same = readFileSync(src).equals(readFileSync(dst)); } catch { /* missing copy = stale */ }
  if (!same) { console.error("web/openapi/openapi.yaml is stale: run `npm run sync:openapi`"); process.exit(1); }
  console.log("openapi copy is current");
} else {
  mkdirSync(path.dirname(dst), { recursive: true });
  copyFileSync(src, dst);
  console.log("copied openapi.yaml to web/openapi/");
}
