// The Private gallery section is a display grouping only: ids with the rk_ prefix leave the main grid and go to Romance or Kissing.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { isPrivateTemplate, privateCategory, splitPrivate } from "../src/private.ts";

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
