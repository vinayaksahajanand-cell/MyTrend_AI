// The Private gallery section is a display grouping only: ids with the rk_ prefix leave the main grid and go to Romance or Kissing.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { PRIVATE_GATE_KEY, isPrivateCandidate, isPrivateTemplate, lockPrivate, privateCategory, privateUnlocked, splitPrivate, unlockPrivate } from "../src/private.ts";

describe("private grouping", () => {
  it("rk_ ids are private; an id with 'kiss' is Kissing, the others Romance", () => {
    assert.equal(isPrivateTemplate("rk_rose_gift_reveal"), true);
    assert.equal(isPrivateTemplate("dn_bhangra_solo"), false);
    assert.equal(privateCategory("rk_duo_slow_dance_kiss"), "kissing");
    assert.equal(privateCategory("rk_rose_gift_reveal"), "romance");
  });
  it("splits a list: nothing is lost, nothing is in two places, main keeps its order", () => {
    const ids = ["mock_solo_1", "rk_rose_gift_reveal", "dn_garba_twirl", "rk_duo_almost_kiss_rain", "rk_window_rain_longing"];
    const { main, priv } = splitPrivate(ids.map((id) => ({ id })));
    assert.deepEqual(main.map((t) => t.id), ["mock_solo_1", "dn_garba_twirl"]);
    assert.deepEqual(priv.romance.map((t) => t.id), ["rk_rose_gift_reveal", "rk_window_rain_longing"]);
    assert.deepEqual(priv.kissing.map((t) => t.id), ["rk_duo_almost_kiss_rain"]);
    assert.equal(main.length + priv.romance.length + priv.kissing.length, ids.length);
  });
});

describe("adult gate (self-declaration, display only)", () => {
  const mem = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k), m }; };
  it("starts locked, unlocks, locks again; a missing or broken store stays locked", () => {
    const s = mem();
    assert.equal(privateUnlocked(s), false);
    unlockPrivate(s); assert.equal(s.m.get(PRIVATE_GATE_KEY), "1"); assert.equal(privateUnlocked(s), true);
    lockPrivate(s); assert.equal(privateUnlocked(s), false);
    assert.equal(privateUnlocked(null), false);
    assert.equal(privateUnlocked({ getItem: () => { throw new Error("blocked"); } }), false);
  });
});

describe("candidate catalogue privacy", () => { it("candidate catalogue: romance and kissing candidates are private by id prefix or by category; everything else stays in the normal tabs", () => {
  assert.equal(isPrivateCandidate({ id: "rk_rose_gift_reveal", category: "romance_kissing" }), true);
  assert.equal(isPrivateCandidate({ id: "custom_love_clip", category: "romance_kissing" }), true);   // a new template in the category without the rk_ prefix is still private
  assert.equal(isPrivateCandidate({ id: "rk_x", category: "dance" }), true);
  assert.equal(isPrivateCandidate({ id: "dn_garba_twirl", category: "dance" }), false);
});
});
