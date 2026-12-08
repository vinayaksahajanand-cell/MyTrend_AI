// The "Private" gallery section: romance and kissing templates are shown apart from the main trends, in two separate categories.
// This is ONLY a display grouping. It never changes consent: every template here goes through the same create screen and the same
// 18+ / photo-permission declarations per person, and the API and worker enforce them exactly as for every other template.
// Template ids with the `rk_` prefix (category `romance_kissing` in the catalogue plan) are the private ones; an id containing "kiss" is Kissing, the rest Romance.
export type PrivateCategory = "romance" | "kissing";
export const PRIVATE_CATEGORIES: [PrivateCategory, string][] = [["romance", "Romance"], ["kissing", "Kissing"]];

export const isPrivateTemplate = (id: string): boolean => id.startsWith("rk_");
export const privateCategory = (id: string): PrivateCategory => (/kiss/i.test(id) ? "kissing" : "romance");

/** Splits a template list into the main trends and the private ones (each private one tagged with its category). */
export function splitPrivate<T extends { id: string }>(list: T[]): { main: T[]; priv: { romance: T[]; kissing: T[] } } {
  const main: T[] = [], priv = { romance: [] as T[], kissing: [] as T[] };
  for (const t of list) {
    if (isPrivateTemplate(t.id)) priv[privateCategory(t.id)].push(t); else main.push(t);
  }
  return { main, priv };
}
