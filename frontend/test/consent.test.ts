// Frontend consent declarations: wording configuration (fail closed in production), validation of both statements per person, and the exact fields sent to the API.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { consentFields, emptyState, incompleteSlots, missingMessage, wordingFrom } from "../src/consent.ts";

const solo = [{ field: "photo" as const, label: "You" }];
const duo = [{ field: "photo" as const, label: "Person on the left" }, { field: "photo_2" as const, label: "Person on the right" }];
const full = { age: true, rights: true };
const state = (a: typeof full, b: typeof full = { age: false, rights: false }) => ({ photo: a, photo_2: b });

describe("wording is configuration", () => {
  it("production without configured text has NO wording (the form is not shown); with both texts it uses them", () => {
    assert.equal(wordingFrom({}), null);
    assert.equal(wordingFrom({ VITE_CONSENT_AGE_TEXT: "only age" }), null);
    assert.equal(wordingFrom({ VITE_CONSENT_AGE_TEXT: " " , VITE_CONSENT_RIGHTS_TEXT: "x" }), null);
    assert.deepEqual(wordingFrom({ VITE_CONSENT_AGE_TEXT: "A", VITE_CONSENT_RIGHTS_TEXT: "R" }), { age: "A", rights: "R", developmentOnly: false });
  });
  it("development falls back to placeholders that say they are not approved", () => {
    const w = wordingFrom({ DEV: true })!;
    assert.equal(w.developmentOnly, true);
    assert.match(w.age, /not approved/); assert.match(w.rights, /not approved/);
  });
});

describe("single person", () => {
  it("needs both statements", () => {
    assert.equal(missingMessage(solo, emptyState()), "Please tick both statements to continue.");
    assert.equal(missingMessage(solo, state({ age: true, rights: false })), "Please tick both statements to continue.");
    assert.equal(missingMessage(solo, state({ age: false, rights: true })), "Please tick both statements to continue.");
    assert.equal(missingMessage(solo, state(full)), "");
  });
  it("sends age and rights, and no second-person fields", () => {
    assert.deepEqual(consentFields(1, state(full)), { ageConfirmed: true, rightsConfirmed: true });
    assert.deepEqual(consentFields(1, emptyState()), { ageConfirmed: false, rightsConfirmed: false });   // never assumed: false is sent as false and the API refuses it
  });
});

describe("two people", () => {
  it("needs both statements for EACH person and names who is missing", () => {
    assert.equal(missingMessage(duo, state(full)), "Please tick both statements for “Person on the right” to continue.");
    assert.equal(missingMessage(duo, state({ age: true, rights: false }, full)), "Please tick both statements for “Person on the left” to continue.");
    assert.equal(missingMessage(duo, emptyState()), "Please tick both statements for “Person on the left” and “Person on the right” to continue.");
    assert.equal(missingMessage(duo, state(full, { age: true, rights: false })), "Please tick both statements for “Person on the right” to continue.");
    assert.equal(missingMessage(duo, state(full, full)), "");
    assert.deepEqual(incompleteSlots(["photo", "photo_2"], state(full, { age: false, rights: true })), ["photo_2"]);
  });
  it("sends all four fields", () => {
    assert.deepEqual(consentFields(2, state(full, full)), { ageConfirmed: true, rightsConfirmed: true, ageConfirmed2: true, rightsConfirmed2: true });
    assert.deepEqual(consentFields(2, state(full, { age: true, rights: false })), { ageConfirmed: true, rightsConfirmed: true, ageConfirmed2: true, rightsConfirmed2: false });
  });
});
