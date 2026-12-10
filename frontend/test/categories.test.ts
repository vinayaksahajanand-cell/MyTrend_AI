// Category helpers: free-text categories must become the same id the server would make, and the chips must be built from the categories really in use.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { DEFAULT_CATEGORIES, categoryChoices, categoryCounts, categoryLabel, slugCategory } from "../src/categories.ts";

describe("categories", () => {
  it("turns free text into a server-safe id", () => {
    assert.equal(slugCategory("Festival Wishes!"), "festival_wishes");
    assert.equal(slugCategory("  --Movie   scene--  "), "movie_scene");
    assert.equal(slugCategory("Ünï ☃"), "n");                      // anything outside a-z0-9 is a separator
    assert.equal(slugCategory("!!!"), "");                        // nothing usable: the form must not submit it
    assert.equal(slugCategory("a".repeat(60)).length, 40);
  });
  it("shows a readable label, never the raw id", () => {
    assert.equal(categoryLabel("movie_scene"), "Movie scene");
    assert.equal(categoryLabel("dance"), "Dance");
  });
  it("offers the built-in categories plus every one in use, once each", () => {
    const c = categoryChoices(["dance", "festival_wishes", null, undefined, "festival_wishes"]);
    assert.deepEqual(c.slice(0, DEFAULT_CATEGORIES.length), DEFAULT_CATEGORIES);
    assert.deepEqual(c.slice(DEFAULT_CATEGORIES.length), ["festival_wishes"]);
  });
  it("counts the categories of a template list, most used first, skipping templates without one", () => {
    assert.deepEqual(categoryCounts([{ category: "dance" }, { category: "action" }, { category: "dance" }, { category: null }, {}, { category: "drama" }]),
      [{ id: "dance", count: 2 }, { id: "action", count: 1 }, { id: "drama", count: 1 }]);
  });
});
