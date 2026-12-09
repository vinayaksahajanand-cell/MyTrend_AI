// DEVELOPMENT ONLY guard for sharing the Vite dev server through a tunnel (ngrok / cloudflared) with a coworker. `apply: "serve"`: absent from `vite build`.
// Traffic that arrives through a tunnel (an x-forwarded-for header, or a Host that is not localhost) is treated as REMOTE and gets three rules:
//   1. the dev admin and the candidate catalogue (upload / delete / validate files on this PC) are never reachable: 403;
//   2. everything else needs the access code (MYTREND_TUNNEL_CODE): a first visit with ?access=<code> sets an HttpOnly cookie, any other request without it gets 401.
//      If MYTREND_TUNNEL_CODE is not set, ALL remote traffic is refused (fail closed), unless MYTREND_TUNNEL_OPEN=1 says the owner chose NO code: then everything except rule 1 is open;
//   3. a request from this PC (no forwarding header, localhost Host) is untouched.
// The access code is not an account: it only keeps strangers who find the tunnel address out. Sign-in, 18+ and photo declarations still apply to every job.
import { createHash, timingSafeEqual } from "node:crypto";
import type { IncomingMessage, ServerResponse } from "node:http";
import type { Plugin } from "vite";

const LOCAL_HOST = /^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/i;
const BLOCKED = ["/__dev/admin", "/__dev/catalogue"];
export const COOKIE = "mt_access";

export type Decision = { kind: "pass" } | { kind: "deny"; status: 401 | 403; message: string } | { kind: "grant"; redirectTo: string };

const digest = (s: string) => createHash("sha256").update(s).digest();
const same = (a: string, b: string) => timingSafeEqual(digest(a), digest(b));

export function isRemote(headers: Record<string, string | string[] | undefined>): boolean {
  const host = String(headers.host ?? "");
  return headers["x-forwarded-for"] !== undefined || !LOCAL_HOST.test(host);
}

export function decide(headers: Record<string, string | string[] | undefined>, rawUrl: string, code: string | undefined, open = false): Decision {
  if (!isRemote(headers)) return { kind: "pass" };
  const url = new URL(rawUrl, "http://x");
  if (BLOCKED.some((p) => url.pathname === p || url.pathname.startsWith(p + "/"))) return { kind: "deny", status: 403, message: "Not available through the tunnel." };
  if (!code) return open ? { kind: "pass" } : { kind: "deny", status: 403, message: "Remote access is not configured." };
  const cookie = String(headers.cookie ?? "").split(";").map((c) => c.trim()).find((c) => c.startsWith(COOKIE + "="))?.slice(COOKIE.length + 1) ?? "";
  if (cookie && same(cookie, code)) return { kind: "pass" };
  const given = url.searchParams.get("access");
  if (given && same(given, code)) { url.searchParams.delete("access"); return { kind: "grant", redirectTo: url.pathname + (url.search || "") }; }
  return { kind: "deny", status: 401, message: "Access code needed: open the link you were sent." };
}

export function devTunnel(code: string | undefined = process.env.MYTREND_TUNNEL_CODE, open: boolean = process.env.MYTREND_TUNNEL_OPEN === "1"): Plugin {
  return {
    name: "mytrend-dev-tunnel-guard",
    apply: "serve",
    enforce: "pre",
    configureServer(server) {
      server.middlewares.use((req: IncomingMessage, res: ServerResponse, next: () => void) => {
        const d = decide(req.headers, req.url ?? "/", code, open);
        if (d.kind === "pass") return next();
        if (d.kind === "grant") {
          res.statusCode = 302;
          res.setHeader("Set-Cookie", `${COOKIE}=${code}; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=43200`);
          res.setHeader("Location", d.redirectTo || "/");
          return void res.end();
        }
        res.statusCode = d.status; res.setHeader("Content-Type", "text/plain; charset=utf-8"); res.setHeader("Cache-Control", "no-store");
        res.end(d.message);
      });
    },
  };
}
