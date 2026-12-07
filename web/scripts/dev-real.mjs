// REAL GENERATION on localhost: the intended command for "frontend -> API -> real worker -> FaceFusion on the owner's Pod -> MP4 back to the frontend".   npm run dev:real [-- --check] [--skip-preflight]
// It does NOT start, stop, pay for or create a Pod, and it never reads a photo. It first checks every precondition (each is an OWNER decision) and prints exactly which are BLOCKED; with any blocked it starts NOTHING.
// When all pass it starts the three existing pieces in the modes proven in the first real GPU test, in ONE terminal (Ctrl+C stops all three):
//   worker  py -3.12 -m worker.local_server --pod --pod-config <approval> --env-file out/pod_session/worker.pod.env   (RemotePodRunner over SSH to the approved Pod; the allowlist gate reads CLAUDE.md on EVERY job)
//   api     scripts/dev-chain.mjs --env ../out/pod_session/api.pod.env                                               (SQLite job file + local storage shared with the worker, loopback notifier)
//   app     the Vite dev server with VITE_GENERATION_MODE=real                                                       (without it the result screen would call a real video a demo sample)
// Demo/mock modes stay separate and unchanged: `npm run dev`, `npm run dev:local-templates`, the compose stack. A mock worker, the stand-in renderer or a sample clip are never started here.
// --set m3  uses the M3 solo test set (out/pod_m3, prepared with `py -3.12 scripts/pod_templates_prepare.py --m3`: ONE template, m3_ironman_labelled) instead of the first-test set (out/pod_session: couch talk + movie scene).
//           The owner approval file and the ledger stay in out/pod_session for both sets.
// --check  runs the gates only (the Pod preflight too only with --preflight) and exits 0/1.   Overrides for tests: REAL_STACK_APPROVAL, REAL_STACK_CLAUDE_MD, REAL_STACK_PORTS=api,app,worker.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repo = path.resolve(webDir, "..");
const argv = process.argv.slice(2);
const flag = (n) => argv.includes(n);
const si = argv.indexOf("--set");
const set = si >= 0 ? argv[si + 1] : "session";
if (!["session", "m3"].includes(set)) { console.error("--set must be m3 (or omitted for the first-test templates)"); process.exit(2); }
const podShared = path.join(repo, "out", "pod_session");                       // approval + ledger (one owner approval per Pod session, whichever template set is used)
const pod = set === "m3" ? path.join(repo, "out", "pod_m3") : podShared;          // registries, templates, env files, job file, storage of the chosen set
const approval = process.env.REAL_STACK_APPROVAL || path.join(podShared, "approval.json");
const claudeMd = process.env.REAL_STACK_CLAUDE_MD || path.join(repo, "CLAUDE.md");
const [apiPort, appPort, workerPort] = (process.env.REAL_STACK_PORTS || "8787,5173,8899").split(",").map(Number);
const rel = (p) => path.relative(repo, p).replace(/\\/g, "/");

const pythons = [["py", ["-3.12"]], ["py", ["-3"]], ["python3", []], ["python", []]];
const python = pythons.find(([c, pre]) => spawnSync(c, [...pre, "-c", "import sys;assert sys.version_info>=(3,9)"], { stdio: "ignore" }).status === 0);
const py = (args, env = {}) => spawnSync(python[0], [...python[1], ...args], { cwd: repo, encoding: "utf8", env: { ...process.env, ...env } });
const answers = (port, host) => new Promise((res) => { const c = net.connect({ port, host, timeout: 800 }); c.once("connect", () => { c.destroy(); res(true); }); c.once("timeout", () => { c.destroy(); res(false); }); c.once("error", () => res(false)); });

const results = [];
const gate = (name, ok, detail, fix = "") => { results.push({ name, ok }); console.log(`${ok ? "PASS   " : "BLOCKED"}  ${name.padEnd(22)} ${detail}${!ok && fix ? "\n         -> " + fix : ""}`); return ok; };

console.log("Real generation on localhost: precondition check (nothing is started until every line is PASS)\n");
const need = ["worker/local_server.py", "scripts/pod_session.py", "scripts/consent_validate.py", ...["worker.pod.env", "api.pod.env", "registry.json", "api_registry.json", "api_catalog.json", "templates"].map((f) => rel(path.join(pod, f)))];
const missing = need.filter((f) => !existsSync(path.join(repo, f)));
gate("files", missing.length === 0, missing.length ? `missing: ${missing.join(", ")}` : "worker, Pod session configuration and the private templates are in place", `run: py -3.12 scripts/pod_templates_prepare.py${set === "m3" ? " --m3" : ""} (free, local)`);
if (!python) { gate("python", false, "Python 3.9+ was not found", "install Python 3.12"); } else {
  gate("python", true, `${python[0]} ${python[1].join(" ")}`.trim());
  const ap = py(["scripts/pod_session.py", "check", approval]);
  const okAp = ap.status === 0 && /a new job would be allowed/.test(ap.stdout);
  const apLine = (ap.stdout || "").split("\n").filter((l) => /approval OK|NOT APPROVED|REFUSED|rate \$|ESTIMATED/.test(l)).map((l) => l.trim()).join(" | ");
  gate("owner approval", okAp, okAp ? apLine : (apLine || "no valid approval file"), `the owner deploys the Pod and gives the written approval (Pod id, rate, cost cap, time limits); then ${rel(approval)} is written (docs/REAL_SOLO_READINESS.md step 3)`);
  const al = py(["-I", "-c", "import sys;sys.path.insert(0,'scripts');import consent_validate as c;e,w=c.source_allowlist_state(sys.argv[1]);print(len(e));print(','.join(x['code'] for x in e) if e else w)", claudeMd]);
  const [count, info] = (al.stdout || "0\n?").trim().split(/\r?\n/);
  gate("photo consent", Number(count) > 0, Number(count) > 0 ? `allowlist ACTIVE for ${count} source image(s): ${info}` : `allowlist not active: ${info}`, "the owner names the exact photo file and gives a fresh written consent statement; only then is the allowlist activated for that one file (never by this script)");
}
const authOk = existsSync(path.join(webDir, ".env.local")) && /^AUTH_JWT_SECRET=/m.test(readFileSync(path.join(webDir, ".env.local"), "utf8"));
gate("sign-in key", authOk, authOk ? "web/.env.local has the local authentication key" : "web/.env.local missing or without AUTH_JWT_SECRET", "run: npm run setup:local");
for (const [label, port] of [["API", apiPort], ["app", appPort], ["worker", workerPort]]) {
  const busy = (await answers(port, "127.0.0.1")) || (await answers(port, "::1"));
  gate(`port ${port} (${label})`, !busy, busy ? "already in use (another API or frontend, possibly the mock or demo mode)" : "free", "stop whatever uses it (Ctrl+C in its terminal): the real stack needs these ports, and the frontend must run in real mode");
}
if (python && !flag("--skip-preflight") && (!flag("--check") || flag("--preflight")) && results.every((r) => r.ok)) {
  console.log("\nPod preflight: connecting to the APPROVED Pod only (uploads the checking agent, read-only checks)...");
  const pf = py(["scripts/pod_session.py", "preflight", approval], { TEMPLATES_JSON: path.join(pod, "registry.json"), TEMPLATES_ROOT: path.join(pod, "templates") });
  const ready = pf.status === 0 && /^READY$/m.test(pf.stdout);
  gate("Pod readiness", ready, ready ? "the Pod answered READY (identity, GPU, 13 models verified)" : (pf.stdout || pf.stderr || "no answer").trim().split("\n").slice(-2).join(" | "), "fetch the models and check the Pod per docs/FIRST_GPU_TEST_CHECKLIST.md section 4 (T+4 to T+8); this needs the owner's go for the download");
}
if (!results.every((r) => r.ok)) {
  const n = results.filter((r) => !r.ok).length;
  console.error(`\n${n} precondition(s) BLOCKED. Nothing was started: no worker, no API, no frontend, no Pod.\nDemo mode needs none of this: npm run dev, or npm run dev:local-templates.`);
  process.exit(1);
}
if (flag("--check")) { console.log("\nAll preconditions pass: `npm run dev:real` would start the worker, the API and the frontend (the Pod preflight was " + (flag("--preflight") ? "run" : "not run in --check") + ")."); process.exit(0); }

// ---- start the three pieces, one terminal
console.log("\nREAL GENERATION MODE: FaceFusion runs on the approved Pod and the Pod costs money while it runs. The result is a real face swap, not the demo clip. Stop the Pod yourself in the RunPod console when done.\n");
const kids = [];
const run = (label, cmd, args, opts) => {
  const c = spawn(cmd, args, { ...opts, stdio: ["ignore", "pipe", "pipe"] });
  const pipe = (s, out) => { let buf = ""; s.on("data", (d) => { buf += d; const lines = buf.split(/\r?\n/); buf = lines.pop() ?? ""; for (const l of lines) out.write(`[${label}] ${l}\n`); }); };
  pipe(c.stdout, process.stdout); pipe(c.stderr, process.stderr);
  c.on("exit", (code) => { console.error(`[${label}] exited (${code}); stopping the other parts`); stopAll(code ?? 1); });
  kids.push(c); return c;
};
let stopping = false;
const stopAll = (code) => { if (stopping) return; stopping = true; for (const k of kids) { try { k.kill(); } catch { /* gone */ } } setTimeout(() => process.exit(code), 800); };
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => stopAll(0));
run("worker", python[0], [...python[1], "-m", "worker.local_server", "--pod", "--pod-config", approval, "--env-file", path.join(pod, "worker.pod.env"), "--claude-md", claudeMd, "--port", String(workerPort)], { cwd: repo, env: { ...process.env, PYTHONUNBUFFERED: "1" } });
run("api", process.execPath, [path.join(webDir, "scripts", "dev-chain.mjs"), "--env", path.join(pod, "api.pod.env"), "--port", String(apiPort)], { cwd: webDir, env: { ...process.env } });
run("app", process.execPath, [path.join(repo, "frontend", "node_modules", "vite", "bin", "vite.js"), "--port", String(appPort), "--strictPort"], { cwd: path.join(repo, "frontend"), env: { ...process.env, VITE_GENERATION_MODE: "real", VITE_API_BASE_URL: `http://localhost:${apiPort}` } });
console.log(`[dev:real] app http://localhost:${appPort}   API http://localhost:${apiPort}   worker 127.0.0.1:${workerPort} (Pod mode)\n`);
