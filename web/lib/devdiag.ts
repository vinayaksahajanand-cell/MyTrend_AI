// Development-only start-up diagnostics for authentication. Real incident (2026-12-02): a dev server started from a terminal that ALREADY had AUTH_JWT_SECRET set ignored a different secret in
// web/.env.local (a variable already present in the environment always wins over .env files, for Next and for `node --env-file`), so every token minted from the file was rejected with a
// bare 401 and nothing said why. This prints the effective key FINGERPRINT at start-up and warns when the environment overrides the file. Secrets are never printed: fingerprints only.
// Never active in production (the caller checks NODE_ENV and this function returns nothing for production as well).
import { fingerprint } from "./auth";

const WATCHED = ["AUTH_JWT_SECRET", "AUTH_ISSUER", "AUTH_AUDIENCE", "AUTH_JWKS_URL"] as const;
const SECRET_KEYS = new Set(["AUTH_JWT_SECRET"]);

/** KEY=VALUE lines of a .env file (comments and blank lines skipped, surrounding quotes removed). A small parser: it only needs the AUTH_* lines. */
export function parseEnvText(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const i = line.indexOf("=");
    if (i <= 0) continue;
    let v = line.slice(i + 1).trim();
    if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) v = v.slice(1, -1);
    out[line.slice(0, i).trim()] = v;
  }
  return out;
}

/** One start-up line saying WHICH template files the API loaded and how many templates they expose (the same rule as lib/catalog.ts: active in the registry AND listed in the catalog), so "why is template X
 *  missing?" is answered by the first lines of the server log. Development only (nothing for production). `registryText` / `catalogText` are the file contents, or null when unreadable. */
export function templateDiagnostics(env: Record<string, string | undefined>, registryText: string | null, catalogText: string | null): string[] {
  if (env.NODE_ENV === "production") return [];
  const reg = env.TEMPLATE_REGISTRY_PATH ?? "(unset)", cat = env.CATALOG_PATH ?? "(unset)";
  let ids: string[] | null = null;
  try {
    const r = JSON.parse(registryText ?? ""), c = JSON.parse(catalogText ?? "");
    ids = (r.templates ?? []).filter((e: { id: string; active?: boolean }) => e.active !== false && c.templates?.[e.id] && c.templates[e.id].listed !== false).map((e: { id: string }) => e.id);
  } catch { /* unreadable: reported below */ }
  const mode = /local_templates/.test(reg) ? "LOCAL TEMPLATES overlay (mock + private real templates)" : "default set";
  return [`[mytrend-api] templates: ${mode}: ${ids ? `${ids.length} exposed (${ids.join(", ")})` : "files unreadable"}; registry=${reg}, catalog=${cat}`];
}

/** The lines to print at start-up (empty when there is nothing to say). `envLocalText` is the content of web/.env.local, or null when there is none. */
export function devAuthDiagnostics(env: Record<string, string | undefined>, envLocalText: string | null): string[] {
  if (env.NODE_ENV === "production") return [];
  const lines: string[] = [];
  if (env.AUTH_JWT_SECRET) lines.push(`[mytrend-api] auth: HS256 key fingerprint ${fingerprint(env.AUTH_JWT_SECRET)} (length ${env.AUTH_JWT_SECRET.length}), issuer ${env.AUTH_ISSUER ?? "(unset)"}, audience ${env.AUTH_AUDIENCE ?? "authenticated"}. A token from \`npm run token\` must show the same fingerprint.`);
  else if (env.AUTH_JWKS_URL) lines.push(`[mytrend-api] auth: asymmetric keys from ${env.AUTH_JWKS_URL}, issuer ${env.AUTH_ISSUER ?? "(unset)"}`);
  else lines.push("[mytrend-api] auth: NO verification key configured (set AUTH_JWT_SECRET or AUTH_JWKS_URL): every request will be answered 503.");
  if (envLocalText !== null) {
    const file = parseEnvText(envLocalText);
    for (const k of WATCHED) {
      if (file[k] === undefined || env[k] === file[k]) continue;
      const show = (v: string | undefined) => (SECRET_KEYS.has(k) ? `fingerprint ${fingerprint(v)} (length ${v?.length ?? 0})` : JSON.stringify(v ?? "(unset)"));
      lines.push(`[mytrend-api] WARNING: ${k} in the ENVIRONMENT (${show(env[k])}) differs from web/.env.local (${show(file[k])}). The environment wins, so this server IGNORES the file's value and a token from \`npm run token\` will be rejected with 401. `
        + `Fix: stop the server, clear the variable in the terminal that started it (PowerShell: Remove-Item Env:${k}; cmd: set ${k}=; bash: unset ${k}), then start it again.`);
    }
  }
  return lines;
}
