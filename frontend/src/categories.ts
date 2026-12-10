// Template categories. The owner can use any category: the server turns free text into a lowercase id (letters, digits and _; at most 40 characters, "general" when empty),
// and the app builds its filter chips from the categories the API really returns, so a new category shows up on its own as soon as one template uses it.
export const DEFAULT_CATEGORIES = ["general", "dance", "action", "drama", "festival", "romance_kissing"];
export const NEW_CATEGORY = "__new__";                 // the value of the "+ New category..." choice in the admin form (never sent to the server)

/** Same rule as the server (web/lib/admin_templates.ts): lowercase, runs of other characters become one "_", no "_" at either end, 40 characters at most. */
export const slugCategory = (v: string): string => v.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40);

/** "movie_scene" -> "Movie scene". A machine id is never shown raw. */
export const categoryLabel = (c: string): string => c.replace(/_/g, " ").replace(/^./, (m) => m.toUpperCase()) || c;

/** The categories offered in the admin form: the built-in ones plus every one already in use, without duplicates. */
export const categoryChoices = (inUse: Iterable<string | null | undefined>): string[] =>
  Array.from(new Set([...DEFAULT_CATEGORIES, ...Array.from(inUse).filter((c): c is string => !!c)]));

/** Counts per category for the filter chips, most used first, then alphabetical. Templates without a category are not counted. */
export function categoryCounts(items: { category?: string | null }[]): { id: string; count: number }[] {
  const m = new Map<string, number>();
  for (const t of items) if (t.category) m.set(t.category, (m.get(t.category) ?? 0) + 1);
  return [...m].map(([id, count]) => ({ id, count })).sort((a, b) => b.count - a.count || (a.id < b.id ? -1 : 1));
}
