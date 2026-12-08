// The user's per-photo declarations on the SQLite job store (the local worker chain shares this file with the Python worker): written in the SAME transaction as the job,
// one row per person, never without the job, and the table refuses a "no".
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { SqliteJobStore } from "../lib/db_sqlite";

const hasSqlite = !!(process as unknown as { getBuiltinModule?: (id: string) => unknown }).getBuiltinModule?.("node:sqlite");
const d = hasSqlite ? describe : describe.skip;
const jid = (n: number) => n.toString(16).padStart(24, "0");
const SHA_A = "a".repeat(64), SHA_B = "b".repeat(64);

d("SqliteJobStore photo_consent", () => {
  let dir: string; let store: SqliteJobStore;
  beforeAll(() => { dir = mkdtempSync(path.join(tmpdir(), "mytrend-sqlite-consent-")); store = new SqliteJobStore(path.join(dir, "jobs.db")); });
  afterAll(async () => { await store.close(); rmSync(dir, { recursive: true, force: true }); });
  const job = (n: number, extra: object = {}) => ({ id: jid(n), templateId: "solo_a", idemKey: `idem-${n}`, inputKey: `uploads/${jid(n)}.png`, inputKey2: null, ...extra });
  const rows = (id: string) => (store as any).db.prepare("SELECT slot, photo_sha256, adult_confirmed, rights_confirmed, wording_version, user_id FROM photo_consent WHERE job_id = ? ORDER BY slot").all(id);

  it("stores one row per person with the job (adult and rights confirmed, wording id, user)", async () => {
    await store.create("u1", job(1, { inputKey2: "uploads/x_2.png", consent: [{ slot: 1, photoSha256: SHA_A, wordingVersion: "pod-test-v1" }, { slot: 2, photoSha256: SHA_B, wordingVersion: "pod-test-v1" }] }));
    expect(rows(jid(1)).map((r: any) => ({ ...r }))).toEqual([
      { slot: 1, photo_sha256: SHA_A, adult_confirmed: 1, rights_confirmed: 1, wording_version: "pod-test-v1", user_id: "u1" },
      { slot: 2, photo_sha256: SHA_B, adult_confirmed: 1, rights_confirmed: 1, wording_version: "pod-test-v1", user_id: "u1" },
    ]);
  });

  it("writes nothing when the deployment has no consent wording (development unchanged)", async () => {
    await store.create("u2", job(2));
    expect(rows(jid(2))).toEqual([]);
  });

  it("no job without its records: a failing record rolls the job back too", async () => {
    await expect(store.create("u3", job(3, { consent: [{ slot: 1, photoSha256: SHA_A, wordingVersion: "v" }, { slot: 1, photoSha256: SHA_B, wordingVersion: "v" }] }))).rejects.toThrow();   // duplicate slot
    expect(await store.getForUser(jid(3), "u3")).toBeNull();
    expect(rows(jid(3))).toEqual([]);
  });

  it("the table refuses a declaration that is a 'no'", () => {
    expect(() => (store as any).db.prepare("INSERT INTO photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) VALUES (?,?,?,?,0,1,'v',0)").run(jid(9), 1, "u", SHA_A)).toThrow();
    expect(() => (store as any).db.prepare("INSERT INTO photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) VALUES (?,?,?,?,1,0,'v',0)").run(jid(9), 1, "u", SHA_A)).toThrow();
  });
});
