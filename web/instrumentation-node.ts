import { readFileSync } from "node:fs";
import path from "node:path";
import { devAuthDiagnostics } from "./lib/devdiag";

/** Prints the development authentication diagnostics (key fingerprint, override warning). Secrets are never printed. */
export function logDevAuthDiagnostics(): void {
  let envLocal: string | null = null;
  try { envLocal = readFileSync(path.join(process.cwd(), ".env.local"), "utf8"); } catch { /* no .env.local */ }
  for (const line of devAuthDiagnostics(process.env, envLocal)) console.log(line);
}
