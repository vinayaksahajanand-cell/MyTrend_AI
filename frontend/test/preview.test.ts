import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { previewIsImage, previewSrc } from "../src/preview.ts";

describe("preview url helpers", () => {
  it("resolves an API path against the API base, keeps an https URL, drops anything else", () => {
    assert.equal(previewSrc("/v1/templates/a/preview", "http://139.59.41.68"), "http://139.59.41.68/v1/templates/a/preview");
    assert.equal(previewSrc("/v1/templates/a/preview", "http://host:8787/"), "http://host:8787/v1/templates/a/preview");
    assert.equal(previewSrc("https://cdn.example/p/a.mp4", "http://host"), "https://cdn.example/p/a.mp4");
    for (const bad of [null, undefined, "", "javascript:alert(1)", "data:text/html,x", "file:///etc/passwd"]) assert.equal(previewSrc(bad as string, "http://host"), null, String(bad));
  });
  it("tells images from videos by the file name", () => {
    for (const u of ["https://x/a.jpg", "https://x/a.PNG?v=1", "https://x/a.webp#t"]) assert.equal(previewIsImage(u), true, u);
    for (const u of ["http://h/v1/templates/a/preview", "https://x/a.mp4", "https://x/a.mp4?x=.jpg2"]) assert.equal(previewIsImage(u), false, u);
  });
});
