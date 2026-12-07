// deleteForUser on the SQLite job store (the local worker chain shares this file with the Python worker): own finished job only; reports kept.
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { SqliteJobStore } from "../lib/db_sqlite";

const hasSqlite = !!(process as unknown as { getBuiltinModule?: (id: string) => unknown }).getBuiltinModule?.("node:sqlite");
const d = hasSqlite ? describe : describe.skip;
const jid = (n: number) => n.toString(16).padStart(24, "0");

d("SqliteJobStore.deleteForUser", () => {
  let dir: string; let store: SqliteJobStore;
  beforeAll(() => { dir = mkdtempSync(path.join(tmpdir(), "mytrend-sqlite-")); store = new SqliteJobStore(path.join(dir, "jobs.db")); });
  afterAll(async () => { await store.close(); rmSync(dir, { recursive: true, force: true }); });
  const job = (n: number) => ({ id: jid(n), templateId: "solo_a", idemKey: `idem-${n}`, inputKey: `uploads/${jid(n)}.png`, inputKey2: null });
  const setState = (n: number, state: string) => (store as any).db.prepare("UPDATE jobs SET state = ? WHERE id = ?").run(state, jid(n));

  it("deletes a finished job of the user (completed or failed), keeps its reports, refuses active and foreign jobs", async () => {
    await store.create("u1", job(1)); setState(1, "completed");                     // the per-user cap of active jobs forces the states to be set as we go
    await store.create("u1", job(2)); setState(2, "failed");
    await store.create("u1", job(3)); setState(3, "processing");
    await store.create("u1", job(4));                                                // stays queued
    await store.create("u2", job(5)); setState(5, "completed");
    expect(await store.createReport("u1", jid(1), "solo_a", "r")).toBe(true);
    expect(await store.deleteForUser(jid(1), "u2")).toBe(false);                    // another user's job
    expect(await store.deleteForUser(jid(3), "u1")).toBe(false);                    // processing
    expect(await store.deleteForUser(jid(4), "u1")).toBe(false);                    // queued
    expect(await store.deleteForUser(jid(1), "u1")).toBe(true);
    expect(await store.deleteForUser(jid(2), "u1")).toBe(true);
    expect(await store.deleteForUser(jid(1), "u1")).toBe(false);                    // already gone
    expect(await store.deleteForUser(jid(9), "u1")).toBe(false);                    // never existed
    expect((await store.listForUser("u1", 10, null)).rows.map((r) => r.id).sort()).toEqual([jid(3), jid(4)]);
    expect((await store.listForUser("u2", 10, null)).rows.map((r) => r.id)).toEqual([jid(5)]);
    expect(((store as any).db.prepare("SELECT COUNT(*) AS c FROM job_reports").get()).c).toBe(1);
  });
});
