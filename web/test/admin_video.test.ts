import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as route from "../app/v1/admin/templates/[id]/video/route";

// The owner's preview of a staged source video. Synthetic bytes in a temp folder; no ffmpeg needed.
const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (s: string | Buffer) => createHash("sha256").update(s).digest("hex");
const BYTES = Buffer.from("not-really-an-mp4-but-served-as-is");
let dir: string, env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-admvid-"));
  const h = sha(BYTES);
  mkdirSync(path.join(dir, "uploads", "t_one"), { recursive: true });
  writeFileSync(path.join(dir, "uploads", "t_one", h + ".mp4"), BYTES);
  writeFileSync(path.join(dir, "state.json"), JSON.stringify({ entries: { t_one: { title: "One", description: "", faces: 1, upload: { sha256: h, size_bytes: BYTES.length, original_name: "a.mp4", at: "2026-12-10T00:00:00Z" }, facts: { width: 720, height: 1280, fps: 30, frames: 150, duration_s: 5 } } } }));
  env = makeEnv();
  process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir;
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const get = (id: string, token: string | null = TOKEN) => call(route.GET, "GET", `/v1/admin/templates/${id}/video`, { token, params: { id } });

describe("GET /v1/admin/templates/<id>/video", () => {
  it("needs the owner token", async () => {
    expect((await get("t_one", null)).status).toBe(401);
    expect((await get("t_one", "wrong-token-wrong-token-wrong-token")).status).toBe(401);
  });
  it("serves the staged video bytes to the owner, never cached", async () => {
    const r = await get("t_one");
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toBe("video/mp4");
    expect(r.headers.get("cache-control")).toBe("private, no-store");
    expect(r.text).toBe(BYTES.toString());
  });
  it("404 for an unknown id or a bad id (no path escape)", async () => {
    expect((await get("nope")).status).toBe(404);
    expect((await get("..%2Fx")).status).toBe(404);
  });
  it("404 when the admin is not configured", async () => {
    delete process.env.ADMIN_TOKEN_SHA256;
    expect((await get("t_one")).status).toBe(404);
  });
});
