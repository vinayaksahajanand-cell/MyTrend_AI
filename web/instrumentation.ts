// Runs once when the Next.js server starts. Development only: prints the effective authentication key fingerprint and warns when the environment overrides web/.env.local
// (see lib/devdiag.ts for the incident this exists for). Does nothing in production. The Node-only work lives in instrumentation-node.ts, imported only under the Node runtime
// (the documented Next.js pattern; importing "node:path" here made the Edge-runtime build step print a warning).
export async function register(): Promise<void> {
  if (process.env.NEXT_RUNTIME === "nodejs" && process.env.NODE_ENV !== "production") {
    const { logDevAuthDiagnostics } = await import("./instrumentation-node");
    logDevAuthDiagnostics();
  }
}
