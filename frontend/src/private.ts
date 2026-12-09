// The "Private" gallery section: romance and kissing templates are shown apart from the main trends, in two separate categories.
// This is ONLY a display grouping. It never changes consent: every template here goes through the same create screen and the same
// 18+ / photo-permission declarations per person, and the API and worker enforce them exactly as for every other template.
// Template ids with the `rk_` prefix (category `romance_kissing` in the catalogue plan) are the private ones; an id containing "kiss" is Kissing, the rest Romance.
export type PrivateCategory = "romance" | "kissing";
export const PRIVATE_CATEGORIES: [PrivateCategory, string][] = [["romance", "Romance"], ["kissing", "Kissing"]];

export const isPrivateTemplate = (id: string): boolean => id.startsWith("rk_");
/** A catalogue CANDIDATE is private when its id has the rk_ prefix or its category is romance_kissing: it is then listed only in the Private (18+) tab of the candidate catalogue. */
export const isPrivateCandidate = (t: { id: string; category: string }): boolean => isPrivateTemplate(t.id) || t.category === "romance_kissing";
export const privateCategory = (id: string): PrivateCategory => (/kiss/i.test(id) ? "kissing" : "romance");

/** Splits a template list into the main trends and the private ones (each private one tagged with its category). */
export function splitPrivate<T extends { id: string }>(list: T[]): { main: T[]; priv: { romance: T[]; kissing: T[] } } {
  const main: T[] = [], priv = { romance: [] as T[], kissing: [] as T[] };
  for (const t of list) {
    if (isPrivateTemplate(t.id)) priv[privateCategory(t.id)].push(t); else main.push(t);
  }
  return { main, priv };
}

// Adult gate for the Private section: the section's templates stay hidden until the visitor declares they are 18 or older.
// This is a SELF-DECLARATION kept in the browser (localStorage), a display gate only: it is not age verification, and it never replaces the per-person
// 18+ and photo-permission declarations on the create screen, which the API and worker enforce for every template.
export const PRIVATE_GATE_KEY = "mytrend.private18";
export function privateUnlocked(store: Pick<Storage, "getItem"> | null): boolean {
  try { return store?.getItem(PRIVATE_GATE_KEY) === "1"; } catch { return false; }
}
export function unlockPrivate(store: Pick<Storage, "setItem"> | null): void {
  try { store?.setItem(PRIVATE_GATE_KEY, "1"); } catch { /* storage unavailable: the gate reopens on reload */ }
}
export function lockPrivate(store: Pick<Storage, "removeItem"> | null): void {
  try { store?.removeItem(PRIVATE_GATE_KEY); } catch { /* nothing to remove */ }
}
