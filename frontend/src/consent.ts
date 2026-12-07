// The two declarations per person (production consent MVP, docs/PRODUCTION_CONSENT_BLOCKER.md): (1) 18 or older, (2) "I own this face or have permission from the person shown".
// Pure logic, no React: tested in test/consent.test.ts. The WORDING is NOT written here as final text: it comes from the build configuration (VITE_CONSENT_AGE_TEXT,
// VITE_CONSENT_RIGHTS_TEXT) so the owner/legal-approved text can be dropped in without a code change. A production build without both texts shows no upload form at all.
export type Field = "photo" | "photo_2";
export interface Declarations { age: boolean; rights: boolean }
export type DeclarationState = Record<Field, Declarations>;
export interface Wording { age: string; rights: string; developmentOnly: boolean }
type Env = { DEV?: boolean; VITE_CONSENT_AGE_TEXT?: string; VITE_CONSENT_RIGHTS_TEXT?: string };

export const NONE: Declarations = { age: false, rights: false };
export const emptyState = (): DeclarationState => ({ photo: { ...NONE }, photo_2: { ...NONE } });

/** The configured wording, or (development only) clearly marked placeholders; null in production when it is not configured (fail closed: no wording, no upload). */
export function wordingFrom(env: Env): Wording | null {
  const age = env.VITE_CONSENT_AGE_TEXT?.trim(), rights = env.VITE_CONSENT_RIGHTS_TEXT?.trim();
  if (age && rights) return { age, rights, developmentOnly: false };
  if (env.DEV) return { age: "[development placeholder, not approved wording] I am 18 or older.", rights: "[development placeholder, not approved wording] I own this face, or I have permission from the person shown.", developmentOnly: true };
  return null;
}

/** Slots whose two declarations are not both given. */
export function incompleteSlots(fields: Field[], d: DeclarationState): Field[] {
  return fields.filter((f) => !(d[f].age === true && d[f].rights === true));
}

/** The message shown when the user tries to continue without both declarations (empty = nothing missing). */
export function missingMessage(slots: { field: Field; label: string }[], d: DeclarationState): string {
  const bad = slots.filter((s) => incompleteSlots([s.field], d).length);
  if (!bad.length) return "";
  if (slots.length === 1) return "Please tick both statements to continue.";
  return `Please tick both statements for ${bad.map((s) => `“${s.label}”`).join(" and ")} to continue.`;
}

/** The fields sent to the API: always both declarations per person, never assumed (false stays false and the API refuses it). */
export function consentFields(faces: 1 | 2, d: DeclarationState) {
  return {
    ageConfirmed: d.photo.age, rightsConfirmed: d.photo.rights,
    ...(faces === 2 ? { ageConfirmed2: d.photo_2.age, rightsConfirmed2: d.photo_2.rights } : {}),
  };
}
