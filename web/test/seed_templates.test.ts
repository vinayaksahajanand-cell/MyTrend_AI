// The committed template seed (deploy/templates_seed + templates/): a fresh clone lists the same templates as the developer's localhost. Reads the real committed files; nothing is written.
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { Catalog } from "../lib/catalog";

const root = path.resolve(__dirname, "..", "..");
const reg = path.join(root, "deploy", "templates_seed", "registry.json");
const cat = path.join(root, "deploy", "templates_seed", "catalog.json");

describe("committed template seed", () => {
  it("every registry entry has its video file under templates/ and is listed by the catalogue (count follows the seed: the admin updates it)", () => {
    const c = new Catalog(reg, cat, { filesRoot: path.join(root, "templates") });
    const listed = c.list();
    expect(listed.length).toBeGreaterThan(0);
    expect(c.excluded).toEqual([]);
    const files: { file: string }[] = JSON.parse(readFileSync(reg, "utf8")).templates;
    expect(files.length).toBe(listed.length);
    for (const t of files) expect(existsSync(path.join(root, "templates", t.file)), t.file).toBe(true);
  });
});
