#!/usr/bin/env node
// One command for the Compose stack (docs/COMPOSE.md).   node infra/compose/mytrend.mjs <command>
//   up [--no-build]   write infra/compose/.env with fresh random LOCAL secrets if it does not exist (never overwrites), check Docker and the host ports, build, start, wait until healthy
//   down              stop and remove the containers; the database, the stored videos and the local test accounts STAY (volumes)
//   reset --yes       like down, and ALSO deletes the volumes (database, videos, test accounts): everything starts empty next time
//   status            docker compose ps          logs [service]   follow the logs
//   smoke [args]      the complete mock-generation smoke test (web/scripts/compose-smoke.mjs; --down stops the stack afterwards, --no-persistence skips the restart check)
// Standard library only. Secrets are random per machine, written once, never printed.
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const envFile = path.join(here, ".env");
const [cmd, ...rest] = process.argv.slice(2);
const secret = (n = 24) => randomBytes(n).toString("base64url");
const alnum = (n = 24) => randomBytes(n).toString("hex");             // the database passwords go into SQL and URLs: hex only

function readEnv() {
  if (!existsSync(envFile)) return {};
  return Object.fromEntries(readFileSync(envFile, "utf8").split(/\r?\n/).filter((l) => l && !l.startsWith("#") && l.includes("=")).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]));
}
function ensureEnv() {
  if (existsSync(envFile)) return false;
  writeFileSync(envFile, [
    "# Written by infra/compose/mytrend.mjs: random LOCAL secrets for this computer only. Git-ignored. Delete the file (and run `reset --yes`) to start over.",
    `DB_ADMIN_PASSWORD=${alnum()}`, `MYTREND_API_PASSWORD=${alnum()}`, `MYTREND_WORKER_PASSWORD=${alnum()}`,
    `AUTH_JWT_SECRET=${secret(36)}`, `S3_ACCESS_KEY_ID=AKIA${alnum(8).toUpperCase()}`, `S3_SECRET_ACCESS_KEY=${secret(30)}`,
    "# Host ports (127.0.0.1 only). Change them here if one is taken.", "API_PORT=8787", "FRONTEND_PORT=5173", "S3_PORT=9000", "STAND_IN_DELAY_S=4", "",
  ].join("\n"), { mode: 0o600 });
  return true;
}
const dc = (args, opts = {}) => spawnSync("docker", ["compose", ...args], { cwd: here, stdio: "inherit", ...opts });
// A port is free only if NOTHING answers on it (on Windows a bind to 127.0.0.1 can succeed next to a listener on 0.0.0.0, and Docker would then shadow that listener) and a wildcard bind works.
const answers = (port, host) => new Promise((res) => { const c = net.connect({ port, host, timeout: 800 }); c.once("connect", () => { c.destroy(); res(true); }); c.once("timeout", () => { c.destroy(); res(false); }); c.once("error", () => res(false)); });
const free = async (port) => {
  if ((await answers(port, "127.0.0.1")) || (await answers(port, "::1"))) return false;
  return new Promise((res) => { const s = net.createServer(); s.once("error", () => res(false)); s.listen(port, () => s.close(() => res(true))); });
};

switch (cmd) {
  case "up": {
    if (spawnSync("docker", ["compose", "version"], { stdio: "ignore" }).status !== 0) { console.error("Docker Compose is not available. Start Docker Desktop first."); process.exit(2); }
    const created = ensureEnv();
    if (created) console.log("wrote infra/compose/.env (random local secrets, not printed)");
    const e = readEnv();
    const running = spawnSync("docker", ["compose", "ps", "-q"], { cwd: here, encoding: "utf8" }).stdout.trim() !== "";
    if (!running) for (const [name, key] of [["API", "API_PORT"], ["frontend", "FRONTEND_PORT"], ["storage stand-in", "S3_PORT"]]) {
      if (!(await free(Number(e[key])))) { console.error(`Port ${e[key]} (${name}) is already in use on this computer. Stop what uses it or change ${key} in infra/compose/.env.`); process.exit(2); }
    }
    const r = dc(["up", "-d", ...(rest.includes("--no-build") ? [] : ["--build"]), "--wait", "--wait-timeout", "240"]);
    if (r.status !== 0) { console.error("\nThe stack did not become healthy. See:  node infra/compose/mytrend.mjs status   and   logs <service>"); process.exit(1); }
    console.log(`\nMytrend_AI is running (local, mock generation, no GPU):\n  app       http://localhost:${e.FRONTEND_PORT}   (register a local test account; any email, a password of 8+ characters, tick 18+)\n  API       http://localhost:${e.API_PORT}/v1/health   docs: http://localhost:${e.API_PORT}/v1/docs\n  stop      node infra/compose/mytrend.mjs down\n  test      node infra/compose/mytrend.mjs smoke`);
    break;
  }
  case "down": process.exit(dc(["down", "--remove-orphans"]).status ?? 1);
  case "reset":
    if (!rest.includes("--yes")) { console.error("reset deletes the database, the stored videos and the local test accounts. Run:  node infra/compose/mytrend.mjs reset --yes"); process.exit(2); }
    process.exit(dc(["down", "--volumes", "--remove-orphans"]).status ?? 1);
  case "status": process.exit(dc(["ps", "-a"]).status ?? 1);
  case "logs": process.exit(dc(["logs", "--tail", "100", "-f", ...rest]).status ?? 1);
  case "smoke": process.exit(spawnSync(process.execPath, [path.join(here, "..", "..", "web", "scripts", "compose-smoke.mjs"), ...rest], { stdio: "inherit" }).status ?? 1);
  default:
    console.error("usage: node infra/compose/mytrend.mjs up [--no-build] | down | reset --yes | status | logs [service] | smoke [--down] [--no-persistence]");
    process.exit(cmd ? 2 : 0);
}
