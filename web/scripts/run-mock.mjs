// Starts the MOCK API (fake data, any token works, NOT the product) on http://localhost:8787, finding Python 3 on Windows, macOS or Linux.
// usage: npm run mock [-- --port 9000]
import { spawn, spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const script = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "docs", "API_HANDOFF", "mock_server", "mock_server.py");
const python = [["py", ["-3"]], ["python3", []], ["python", []]].find(([cmd, pre]) => {
  const r = spawnSync(cmd, [...pre, "--version"], { encoding: "utf8" });
  return r.status === 0 && /Python 3\./.test((r.stdout || "") + (r.stderr || ""));
});
if (!python) { console.error("Python 3 was not found (tried py, python3, python). Install Python 3.9+ to run the mock."); process.exit(2); }
const child = spawn(python[0], [...python[1], script, ...process.argv.slice(2)], { stdio: "inherit" });
child.on("exit", (code) => process.exit(code ?? 0));
process.on("SIGINT", () => child.kill("SIGINT"));
