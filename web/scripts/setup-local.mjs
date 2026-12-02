// One-time local setup for the no-GPU, no-accounts development API: writes web/.env.local with freshly generated random secrets and safe development settings.
// usage: npm run setup:local        Never overwrites an existing .env.local (delete it yourself to start over). .env.local is git-ignored; the secrets are random and local only.
import { randomBytes } from "node:crypto";
import { existsSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const file = path.join(webDir, ".env.local");
if (existsSync(file)) {
  console.log(".env.local already exists: not touching it. Delete it first if you want a fresh one.");
  process.exit(0);
}
const secret = () => randomBytes(36).toString("base64url");
writeFileSync(file, [
  "# Local development settings written by `npm run setup:local`. Git-ignored. Random local secrets: not real credentials.",
  "NODE_ENV=development",
  "AUTH_ISSUER=https://dev.invalid/auth/v1",
  "AUTH_AUDIENCE=authenticated",
  `AUTH_JWT_SECRET=${secret()}`,
  "STORAGE_DRIVER=local",
  "LOCAL_STORAGE_DIR=./storage_local",
  "PUBLIC_BASE_URL=http://localhost:8787",
  `MEDIA_SIGNING_SECRET=${secret()}`,
  "# No database and no GPU: jobs are held in memory and progress is simulated (every video is one sample clip).",
  "API_STORE=memory",
  "DEV_SIMULATE_SPEED=1",
  "# Test templates that ALWAYS fail, to build the failed-job screens (see data/dev/catalog.json):",
  "DEV_SIMULATE_FAILURES=mock_fail_no_face=NO_FACE,mock_fail_duo=NO_FACE_2,mock_fail_service=TIMEOUT",
  "DEV_SAMPLE_VIDEO=../docs/API_HANDOFF/mock_server/sample_mock_video.mp4",
  "TEMPLATE_REGISTRY_PATH=./data/dev/registry.json",
  "CATALOG_PATH=./data/dev/catalog.json",
  "# Rate limits are relaxed here so running the demos repeatedly does not trip them (production defaults: 240 reads and 10 job submissions per user per minute).",
  "# Lower these to see how your app handles 429 RATE_LIMITED (it carries a Retry-After header).",
  "RATE_LIMIT_USER_READ_PER_MIN=2400",
  "RATE_LIMIT_USER_WRITE_PER_MIN=120",
  "# Browser apps: the exact origins allowed to call the API (add your frontend's dev origin).",
  "API_CORS_ORIGINS=http://localhost:3000,http://localhost:5173,http://localhost:4200,http://localhost:8081",
  "",
].join("\n"), { mode: 0o600 });
console.log("wrote web/.env.local\nNext:  npm run dev        (API on http://localhost:8787)\n       npm run token      (prints a test access token; send it as  Authorization: Bearer <token>)");
