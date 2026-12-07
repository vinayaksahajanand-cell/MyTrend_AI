// LOCAL container smoke test of the API image (web/Dockerfile). Free, nothing leaves this computer except the image BUILD (base image and npm packages are downloaded) when you do not pass --skip-build.
//   node scripts/container-smoke.mjs [--skip-build] [--image mytrend-api:smoke] [--keep]       (or: npm run container:smoke)
// Needs Docker and the local image postgres:16-alpine (the same one scripts/run_web_tests.py uses; never pulled by this script). It starts a THROWAWAY PostgreSQL with the project's migrations on a private
// network, runs the API image in PRODUCTION mode against it (read-only filesystem, all capabilities dropped, non-root), and checks:
//   startup and the Docker health status, GET /v1/health, authentication with a freshly minted token, the OpenAPI route, security headers, non-root, no secret in the logs,
//   environment configuration (a PORT override works; four invalid production configurations FAIL CLOSED: 503, unhealthy, no detail in the answer, no secret in the logs),
//   graceful shutdown (an in-flight request is still answered after `docker stop`; Next.js handles SIGTERM itself and exits with 143 = 128 + 15, which is its deliberate convention; 137 would mean it was killed).
// All secrets are random per run and never printed. Everything it creates is removed at the end (unless --keep). Exit code 0 only when every check passed.
import { spawn, spawnSync } from "node:child_process";
import { randomBytes, randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { SignJWT } from "jose";

const here = path.dirname(fileURLToPath(import.meta.url));
const webDir = path.resolve(here, "..");
const repo = path.resolve(webDir, "..");
const argv = process.argv.slice(2);
const flag = (n) => argv.includes(n);
const image = argv.includes("--image") ? argv[argv.indexOf("--image") + 1] : "mytrend-api:smoke";
const run = randomBytes(3).toString("hex");
const net_ = `mytrend-smoke-${run}`, pgName = `mytrend-smoke-pg-${run}`;
const containers = [pgName];
const secret = () => randomBytes(24).toString("base64url");
const S = { jwt: secret() + secret(), admin: secret(), api: secret(), worker: secret(), s3key: "AKIA" + randomBytes(8).toString("hex").toUpperCase(), s3secret: secret() + secret(), media: secret() + secret() };
const ISSUER = "https://smoke.invalid/auth/v1";

const docker = (args, input) => spawnSync("docker", args, { encoding: "utf8", input, maxBuffer: 64 * 1024 * 1024 });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const redact = (t) => Object.values(S).reduce((x, v) => x.split(v).join("***"), String(t));
async function check(name, fn) {
  const t0 = Date.now(); let ok = false, note = "";
  try { const r = await fn(); ok = r === true || (r && r.ok === true); note = r && r.note ? r.note : ""; } catch (e) { note = redact(e?.message ?? e); }
  results.push(ok);
  console.log(redact(`${ok ? "PASS" : "FAIL"}  ${name.padEnd(86)} ${String(Date.now() - t0).padStart(6)} ms${ok ? (note ? "  " + note : "") : "   <- " + (note || "failed")}`));
  return ok;
}

const have = docker(["version", "--format", "{{.Server.Version}}"]);
if (have.status !== 0) { console.error("Docker is not available."); process.exit(2); }
if (docker(["image", "inspect", "postgres:16-alpine"]).status !== 0) { console.error("The local image postgres:16-alpine is missing (this script never pulls it)."); process.exit(2); }

function apiEnv(extra = {}, drop = []) {
  const env = {
    NODE_ENV: "production", AUTH_ISSUER: ISSUER, AUTH_AUDIENCE: "authenticated", AUTH_JWT_SECRET: S.jwt,
    DATABASE_URL_API: `postgres://mytrend_api:${S.api}@${pgName}:5432/mytrend`,
    STORAGE_DRIVER: "s3", S3_ENDPOINT: "https://storage.smoke.invalid", S3_BUCKET: "smoke-bucket", S3_ACCESS_KEY_ID: S.s3key, S3_SECRET_ACCESS_KEY: S.s3secret, S3_REGION: "auto",
    TEMPLATE_REGISTRY_PATH: "/app/data/registry.json", CATALOG_PATH: "/app/data/catalog.json", API_CORS_ORIGINS: "https://app.smoke.invalid", VIDEO_RETENTION_DAYS: "30",
    ...extra,
  };
  for (const k of drop) delete env[k];
  return env;
}
function startApi(name, env, { port = 8787 } = {}) {
  containers.push(name);
  const args = ["run", "-d", "--name", name, "--network", net_, "-p", `127.0.0.1:0:${port}`, "--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
    "--health-interval", "2s", "--health-timeout", "3s", "--health-start-period", "2s", "--health-retries", "3",
    "-v", `${path.join(webDir, "data", "dev")}:/app/data:ro`];
  for (const [k, v] of Object.entries(env)) args.push("-e", `${k}=${v}`);
  args.push(image);
  const r = docker(args);
  if (r.status !== 0) throw new Error("docker run failed: " + redact(r.stderr).slice(-200));
  const p = docker(["port", name, `${port}/tcp`]).stdout.trim().split("\n")[0];
  return { name, base: `http://127.0.0.1:${p.split(":").pop()}` };
}
const health = (name) => docker(["inspect", "--format", "{{.State.Health.Status}}", name]).stdout.trim();
async function waitHealth(name, want, ms) { const end = Date.now() + ms; let h = ""; while (Date.now() < end) { h = health(name); if (h === want) return true; await sleep(500); } throw new Error(`health is "${h}", wanted "${want}"`); }
const logsOf = (name) => { const r = docker(["logs", name]); return r.stdout + r.stderr; };
const get = async (base, p, headers = {}) => { const r = await fetch(base + p, { headers, signal: AbortSignal.timeout(15000) }); return { status: r.status, headers: r.headers, text: await r.text() }; };

let exitCode = 1;
try {
  // ---------------------------------------------------------------- build
  if (!flag("--skip-build")) {
    await check(`image builds (docker build ${image})`, () => { const r = docker(["build", "-t", image, webDir]); return r.status === 0 ? true : { ok: false, note: redact(r.stderr).split("\n").slice(-6).join(" | ") }; });
  }
  await check("image exists and runs as a non-root user, with the HEALTHCHECK and STOPSIGNAL configured", () => {
    const c = JSON.parse(docker(["image", "inspect", image, "--format", "{{json .Config}}"]).stdout);
    const hc = (c.Healthcheck?.Test ?? []).join(" ");
    return c.User && c.User !== "root" && c.User !== "0" && hc.includes("/v1/health") && c.StopSignal === "SIGTERM" && (c.Env ?? []).includes("NODE_ENV=production") ? { ok: true, note: `user=${c.User}` } : { ok: false, note: `user=${c.User} stop=${c.StopSignal}` };
  });
  await check("the image contains no .env file, no secret file and no test or local-storage folder", () => {
    const r = docker(["run", "--rm", "--entrypoint", "sh", image, "-c", "find /app -maxdepth 3 \\( -name '.env*' -o -name 'storage_local' -o -name 'test' \\) -not -path '*/node_modules/*' | head"]);
    return r.stdout.trim() === "" ? true : { ok: false, note: r.stdout.trim().split("\n").join(", ") };
  });

  // ---------------------------------------------------------------- throwaway database
  docker(["network", "create", net_]);
  let r = docker(["run", "-d", "--rm", "--name", pgName, "--network", net_, "-e", `POSTGRES_PASSWORD=${S.admin}`, "-e", "POSTGRES_DB=mytrend", "postgres:16-alpine"]);
  if (r.status !== 0) throw new Error("could not start the throwaway database: " + redact(r.stderr).slice(-200));
  let ready = 0; const t0 = Date.now();
  while (ready < 3 && Date.now() - t0 < 90000) { ready = docker(["exec", pgName, "psql", "-U", "postgres", "-d", "mytrend", "-tAc", "select 1"]).stdout.trim() === "1" ? ready + 1 : 0; await sleep(700); }
  if (ready < 3) throw new Error("the throwaway database did not become ready");
  for (const mig of ["001_jobs.sql", "003_dispatch.sql", "006_duo.sql", "007_api.sql", "008_reports.sql", "009_delete.sql"]) {
    const m = docker(["exec", "-i", pgName, "psql", "-U", "postgres", "-d", "mytrend", "-v", "ON_ERROR_STOP=1", "-q"], readFileSync(path.join(repo, "infra", "sql", mig), "utf8"));
    if (m.status !== 0) throw new Error(`migration ${mig} failed: ` + redact(m.stderr).slice(-200));
  }
  const pw = docker(["exec", "-i", pgName, "psql", "-U", "postgres", "-d", "mytrend", "-v", "ON_ERROR_STOP=1", "-q"], `ALTER ROLE mytrend_api PASSWORD '${S.api}'; ALTER ROLE mytrend_worker PASSWORD '${S.worker}';`);
  if (pw.status !== 0) throw new Error("could not set the role passwords");

  // ---------------------------------------------------------------- the good container
  const token = await new SignJWT({ role: "authenticated" }).setProtectedHeader({ alg: "HS256" }).setSubject(randomUUID()).setIssuer(ISSUER).setAudience("authenticated").setIssuedAt().setExpirationTime("1h").sign(new TextEncoder().encode(S.jwt));
  const api = startApi(`mytrend-smoke-api-${run}`, apiEnv());
  await check("startup: the container becomes healthy (Docker HEALTHCHECK) with a read-only filesystem, no capabilities, non-root", () => waitHealth(api.name, "healthy", 60000));
  await check("GET /v1/health -> 200 {status: ok} with X-Request-Id, nosniff and no X-Powered-By", async () => {
    const x = await get(api.base, "/v1/health");
    return x.status === 200 && JSON.parse(x.text).status === "ok" && /^[0-9a-f-]{36}$/.test(x.headers.get("x-request-id") ?? "") && x.headers.get("x-content-type-options") === "nosniff" && !x.headers.has("x-powered-by");
  });
  await check("authentication in the container: no token 401, garbage 401, a minted token 200 (templates)", async () => {
    const a = await get(api.base, "/v1/templates"), b = await get(api.base, "/v1/templates", { Authorization: "Bearer garbage" }), c = await get(api.base, "/v1/templates", { Authorization: "Bearer " + token });
    return a.status === 401 && b.status === 401 && c.status === 200 && Array.isArray(JSON.parse(c.text).templates) ? { ok: true, note: `${JSON.parse(c.text).templates.length} template(s) (production review withholds mock data)` } : { ok: false, note: `${a.status}/${b.status}/${c.status}` };
  });
  await check("the API reaches the database: GET /v1/jobs with a token -> 200 {jobs: []}", async () => {
    const x = await get(api.base, "/v1/jobs", { Authorization: "Bearer " + token });
    return x.status === 200 && Array.isArray(JSON.parse(x.text).jobs);
  });
  await check("GET /v1/openapi.yaml -> 200 and contains the contract (the file is inside the image)", async () => { const x = await get(api.base, "/v1/openapi.yaml"); return x.status === 200 && x.text.startsWith("openapi: 3.1") && x.text.includes("/v1/jobs/{job_id}"); });
  await check("CORS: an allowed origin gets its header, an unknown origin gets none", async () => {
    const ok = await get(api.base, "/v1/health", { Origin: "https://app.smoke.invalid" }), bad = await get(api.base, "/v1/health", { Origin: "https://evil.invalid" });
    return ok.headers.get("access-control-allow-origin") === "https://app.smoke.invalid" && !bad.headers.get("access-control-allow-origin");
  });
  await check("the process is not root (uid != 0) and PID 1 is the Next.js server (no shell wrapper)", () => { const u = docker(["exec", api.name, "id", "-u"]).stdout.trim(), p = docker(["exec", api.name, "sh", "-c", "cat /proc/1/comm"]).stdout.trim(); return u !== "0" && u !== "" && /^(node|next-server)/.test(p) ? { ok: true, note: `uid=${u}` } : { ok: false, note: `uid=${u} pid1=${p}` }; });
  await check("no secret (JWT key, database password, storage key) appears in the container log", () => { const l = logsOf(api.name); const hit = Object.entries(S).filter(([, v]) => l.includes(v)).map(([k]) => k); return hit.length === 0 ? true : { ok: false, note: "found: " + hit.join(", ") }; });

  // ---------------------------------------------------------------- environment configuration
  const port9 = startApi(`mytrend-smoke-port-${run}`, apiEnv({ PORT: "9100" }), { port: 9100 });
  const bad = {
    "AUTH_ISSUER missing": startApi(`mytrend-smoke-bad1-${run}`, apiEnv({}, ["AUTH_ISSUER"])),
    "DATABASE_URL_API missing": startApi(`mytrend-smoke-bad2-${run}`, apiEnv({}, ["DATABASE_URL_API"])),
    "the in-memory store in production": startApi(`mytrend-smoke-bad3-${run}`, apiEnv({ API_STORE: "memory" }, ["DATABASE_URL_API"])),
    "local storage in production": startApi(`mytrend-smoke-bad4-${run}`, apiEnv({ STORAGE_DRIVER: "local", LOCAL_STORAGE_DIR: "/tmp/x", PUBLIC_BASE_URL: "https://api.smoke.invalid", MEDIA_SIGNING_SECRET: S.media })),
    "a wildcard CORS list in production": startApi(`mytrend-smoke-bad5-${run}`, apiEnv({ API_CORS_ORIGINS: "*" })),
  };
  await check("environment: PORT=9100 changes the listening port and the HEALTHCHECK follows it (healthy)", async () => { await waitHealth(port9.name, "healthy", 60000); return (await get(port9.base, "/v1/health")).status === 200; });
  for (const [label, c] of Object.entries(bad)) {
    await check(`fails closed: ${label} -> /v1/health 503 with no detail, container UNHEALTHY, no secret in the log`, async () => {
      const x = await get(c.base, "/v1/health");
      const body503 = x.status === 503 && !/ECONN|password|secret|AUTH_|DATABASE|S3_|configuration/i.test(x.text);
      await waitHealth(c.name, "unhealthy", 40000);
      const l = logsOf(c.name); const hit = Object.entries(S).filter(([, v]) => l.includes(v)).map(([k]) => k);
      return body503 && hit.length === 0 ? true : { ok: false, note: `status ${x.status} body ${x.text.slice(0, 80)} leaked ${hit.join(",")}` };
    });
  }

  // ---------------------------------------------------------------- graceful shutdown
  await check("graceful shutdown: a request in flight when `docker stop` arrives is still answered, then the container exits by itself (143 = handled SIGTERM)", async () => {
    const url = new URL(api.base); const boundary = "----smoke" + run; const body = Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="template_id"\r\n\r\nsolo_a\r\n--${boundary}--\r\n`);
    const head = `POST /v1/jobs HTTP/1.1\r\nHost: ${url.host}\r\nAuthorization: Bearer ${token}\r\nContent-Type: multipart/form-data; boundary=${boundary}\r\nContent-Length: ${body.length}\r\nConnection: close\r\n\r\n`;
    const sock = net.connect(Number(url.port), "127.0.0.1"); await new Promise((res, rej) => { sock.once("connect", res); sock.once("error", rej); });
    let reply = ""; sock.on("data", (d) => { reply += d.toString("latin1"); }); const closed = new Promise((res) => sock.on("close", res));
    sock.write(head); sock.write(body.subarray(0, 20));                                            // the request is now in flight, incomplete
    await sleep(500);
    const t0 = Date.now(); const stopper = spawn("docker", ["stop", "-t", "25", api.name], { stdio: "ignore" }); const stopped = new Promise((res) => stopper.on("close", res));
    await sleep(1500);                                                                              // SIGTERM has reached the server by now
    sock.write(body.subarray(20));                                                                  // finish the request AFTER the stop signal
    await Promise.race([closed, sleep(15000)]); await stopped;
    const secs = (Date.now() - t0) / 1000; const exit = docker(["inspect", "--format", "{{.State.ExitCode}}", api.name]).stdout.trim();
    const status = /^HTTP\/1\.1 (\d{3})/.exec(reply)?.[1];
    return status && (exit === "0" || exit === "143") && secs < 25 ? { ok: true, note: `answered HTTP ${status} after the stop signal; exit code ${exit}; stopped in ${secs.toFixed(1)} s` } : { ok: false, note: `reply=${status ?? "none"} exit=${exit} after ${secs.toFixed(1)} s` };
  });
  await check("graceful shutdown: an idle container stops quickly (SIGTERM handled: exit 143 or 0, not 137 = killed after the timeout)", async () => {
    const t0 = Date.now(); docker(["stop", "-t", "25", port9.name]); const secs = (Date.now() - t0) / 1000; const exit = docker(["inspect", "--format", "{{.State.ExitCode}}", port9.name]).stdout.trim();
    return (exit === "0" || exit === "143") && secs < 10 ? { ok: true, note: `${secs.toFixed(1)} s, exit ${exit}` } : { ok: false, note: `${secs.toFixed(1)} s, exit ${exit}` };
  });
  exitCode = results.every(Boolean) ? 0 : 1;
} catch (e) {
  console.error("smoke test stopped:", redact(e?.message ?? e));
} finally {
  if (!flag("--keep")) {
    for (const c of containers) docker(["rm", "-f", c]);
    docker(["network", "rm", net_]);
    console.log("throwaway containers and network removed (the image is kept)");
  }
  console.log(`\n${results.filter(Boolean).length}/${results.length} checks passed`);
  process.exit(exitCode);
}
