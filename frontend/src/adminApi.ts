// Client of the PRODUCTION owner-only template admin (web/lib/admin_templates.ts: /v1/admin/templates). Pure: fetch and token are passed in, nothing is stored.
// The owner token is NOT a user session: the page keeps it in memory only (never localStorage, never a URL) and sends it only as a Bearer header.
/** How a two-person template picks each face in the worker (see web/lib/face_selection.ts). */
export type FaceSelection = { mode: "default" } | { mode: "position"; swap?: boolean } | { mode: "reference"; reference_frame: number; distance: number; swap?: boolean }
  | { mode: "position_reference"; reference_frame: number; distance: number; swap?: boolean };
/** Per-template render settings (see web/lib/render_settings.ts): the mask, FaceFusion mask blur and padding, the face-detector score and an optional face enhancer. All optional except `mask`. */
/** One PART of a template (see web/lib/segments.ts): from its start frame to the next part's start (the last part runs to the end), with its own mask, face selection (two-person templates) and enhancer. */
export interface SegmentPart { start: number; mask: "box" | "occlusion" | "region" | "occlusion_many"; face_selection?: FaceSelection; enhancer: { model: "gfpgan_1.4"; blend: number } | null }
export interface RenderSettings { mask: "box" | "occlusion" | "region" | "occlusion_many"; mask_blur?: number; mask_padding?: [number, number, number, number]; detector_score?: number; enhancer?: { model: "gfpgan_1.4"; blend: number } | null }
export interface StagedTemplate { render_settings?: RenderSettings; face_selection?: FaceSelection; segments?: SegmentPart[]; frames?: number; fps?: number; id: string; title: string; description: string; category: string; faces: 1 | 2; slot_labels: [string, string] | null; sha256: string; size_bytes: number; duration_s: number; width: number; height: number; uploaded_at: string; validation: string; published: boolean; partner?: string; approval?: "pending" | "approved" | "rejected"; reject_reason?: string }
export interface NewTemplateInput { video: File | Blob; title: string; description?: string; category?: string; faces: 1 | 2; slotLabels?: [string, string] | null; id?: string }
export interface Partner { id: string; name: string; status: "active" | "revoked"; created: string; expires: string | null; categories?: string[] | null }
export interface PublishResult { id: string; file: string; sha256: string; registry_sha256: string; uploaded: boolean }
export type Fetch = typeof fetch;

export class AdminApiError extends Error { status: number; constructor(status: number, message: string) { super(message); this.status = status; } }

const base = (b: string) => b.replace(/\/+$/, "");

// This browser's device id for the owner login's device limit (the API allows the first 4 devices). Random, made once, kept in localStorage; it is NOT the token and unlocks nothing alone.
export const DEVICE_KEY = "mytrend.admin.device";
export function deviceId(store: Pick<Storage, "getItem" | "setItem"> | null = typeof localStorage === "undefined" ? null : localStorage): string {
  try { const old = store?.getItem(DEVICE_KEY); if (old && /^[A-Za-z0-9_-]{16,64}$/.test(old)) return old; } catch { /* storage blocked */ }
  const bytes = new Uint8Array(24); crypto.getRandomValues(bytes);
  const id = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  try { store?.setItem(DEVICE_KEY, id); } catch { /* the id then lasts for this page load only, and counts as a new device next time */ }
  return id;
}
export interface AdminDevice { id: string; label: string; first_seen: string; last_seen: string; current: boolean }
async function run<T>(f: Fetch, url: string, init: RequestInit, token: string, ok: (b: any) => T, raw = false): Promise<T> {
  if (!token.trim()) throw new AdminApiError(0, "Enter the owner token first.");
  let res: Response;
  const auth = { ...(init.headers as Record<string, string> | undefined), Authorization: `Bearer ${token.trim()}` };
  const withDevice = { ...auth, "X-Mytrend-Device": deviceId(), "X-Mytrend-Device-Name": (typeof navigator === "undefined" ? "browser" : navigator.platform || "browser").slice(0, 40) };
  try { res = await f(url, { ...init, headers: withDevice }); }
  catch {
    // An API that predates the device limit does not list the device headers in its CORS answer, so the browser refuses the call before it is sent. Retry once with the token only; such an API has no device limit to apply.
    try { res = await f(url, { ...init, headers: auth }); }
    catch { throw new AdminApiError(0, "Could not reach the API (is it running, and does API_CORS_ORIGINS include this page's address?)."); }
  }
  const body = res.status === 204 ? null : raw && res.ok ? await res.blob() : await res.json().catch(() => null);
  if (res.status === 404 && body?.error?.code === "NOT_FOUND" && init.method === undefined && !raw) throw new AdminApiError(404, "The admin is not enabled on this API (ADMIN_TOKEN_SHA256 / ADMIN_TEMPLATES_DIR).");
  if (res.status === 401) throw new AdminApiError(401, "The owner token was refused.");
  if (!res.ok) throw new AdminApiError(res.status, String(body?.error?.message || `HTTP ${res.status}`));
  return ok(body);
}

export interface PublishedTemplate { id: string; title: string; description?: string; faces: 1 | 2; duration_s: number; width: number; height: number; preview_url: string | null; slot_labels?: [string, string]; section: "main" | "private"; private_category?: "romance" | "kissing" }
export interface PublishedList { templates: PublishedTemplate[]; withheld: { id: string; reasons: string[] }[] }
/** What is LIVE on this API right now (published, not staged). section = "private" gives the Private tab only. A 404 means the API predates this call. */
export const listPublished = (f: Fetch, baseUrl: string, token: string, section?: "private" | "main") =>
  run(f, `${base(baseUrl)}/v1/admin/catalog${section ? `?section=${section}` : ""}`, {}, token, (b): PublishedList => ({ templates: (b?.templates ?? []) as PublishedTemplate[], withheld: (b?.withheld ?? []) as PublishedList["withheld"] }));
export const listStaged = (f: Fetch, baseUrl: string, token: string) => run(f, `${base(baseUrl)}/v1/admin/templates`, {}, token, (b) => (b?.templates ?? []) as StagedTemplate[]);
/** One click: bakes the AI label, updates the registry and catalog, uploads to the bucket. Slow (a minute or so): the server encodes the video. */
export const publishTemplate = (f: Fetch, baseUrl: string, token: string, id: string) =>
  run(f, `${base(baseUrl)}/v1/admin/templates/${encodeURIComponent(id)}/publish`, { method: "POST" }, token, (b) => ({ template: b.template as StagedTemplate, publish: b.publish as PublishResult }));
/** Refuses a pending PARTNER template; the partner sees the reason. (Approving = publishTemplate.) */
export const rejectTemplate = (f: Fetch, baseUrl: string, token: string, id: string, reason: string) =>
  run(f, `${base(baseUrl)}/v1/admin/templates/${encodeURIComponent(id)}/reject`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason }) }, token, (b) => b.template as { id: string; status: string });
/** Sets a two-person staged template's face selection; it takes effect at the next Publish. */
export const setFaceSelection = (f: Fetch, baseUrl: string, token: string, id: string, selection: FaceSelection) =>
  run(f, `${base(baseUrl)}/v1/admin/templates/${encodeURIComponent(id)}/face-selection`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(selection) }, token, (b) => b.template as StagedTemplate);
/** Declares who each photo slot of a two-person staged template is (e.g. "Woman on the left", "Man on the right"). Display text only; a live template's listing updates at once. */
export const setSlotLabels = (f: Fetch, baseUrl: string, token: string, id: string, slotLabels: [string, string]) =>
  run(f, `${base(baseUrl)}/v1/admin/templates/${encodeURIComponent(id)}/slot-labels`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ slot_labels: slotLabels }) }, token, (b) => b.template as StagedTemplate);
/** Sets a staged template's render settings; they take effect at the next Publish. */
export const setRenderSettings = (f: Fetch, baseUrl: string, token: string, id: string, settings: RenderSettings) =>
  run(f, `${base(baseUrl)}/v1/admin/templates/${encodeURIComponent(id)}/render-settings`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }, token, (b) => b.template as StagedTemplate);
/** Sets a staged template's PARTS (2 to 6; an empty list removes them); they take effect at the next Publish. */
export const setSegments = (f: Fetch, baseUrl: string, token: string, id: string, parts: SegmentPart[]) =>
  run(f, `${base(baseUrl)}/v1/admin/templates/${encodeURIComponent(id)}/segments`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ parts }) }, token, (b) => b.template as StagedTemplate);
export const deleteStaged = (f: Fetch, baseUrl: string, token: string, id: string) => run(f, `${base(baseUrl)}/v1/admin/templates/${encodeURIComponent(id)}`, { method: "DELETE" }, token, () => undefined);
export function stageTemplate(f: Fetch, baseUrl: string, token: string, n: NewTemplateInput) {
  const fd = new FormData();
  fd.append("title", n.title); fd.append("faces", String(n.faces));
  if (n.description) fd.append("description", n.description);
  if (n.category) fd.append("category", n.category);
  if (n.id) fd.append("id", n.id);
  if (n.faces === 2 && n.slotLabels) { fd.append("slot_label_1", n.slotLabels[0]); fd.append("slot_label_2", n.slotLabels[1]); }
  fd.append("video", n.video, "template.mp4");
  return run(f, `${base(baseUrl)}/v1/admin/templates`, { method: "POST", body: fd }, token, (b) => b.template as StagedTemplate);
}

export const listPartners = (f: Fetch, baseUrl: string, token: string) => run(f, `${base(baseUrl)}/v1/admin/partners`, {}, token, (b) => (b?.partners ?? []) as Partner[]);
/** Creates an API user (partner key). The returned `key` is shown ONCE: the server stores only its hash. */
export const createPartner = (f: Fetch, baseUrl: string, token: string, name: string, expires?: string, categories?: string) =>
  run(f, `${base(baseUrl)}/v1/admin/partners`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, ...(expires ? { expires } : {}), ...(categories ? { categories } : {}) }) }, token, (b) => ({ key: String(b.key), partner: b.partner as Partner }));
export const revokePartner = (f: Fetch, baseUrl: string, token: string, id: string) => run(f, `${base(baseUrl)}/v1/admin/partners/${encodeURIComponent(id)}`, { method: "DELETE" }, token, (b) => b.partner as Partner);

export const listDevices = (f: Fetch, baseUrl: string, token: string) => run(f, `${base(baseUrl)}/v1/admin/devices`, {}, token, (b) => ({ max: Number(b?.max_devices ?? 0), devices: (b?.devices ?? []) as AdminDevice[] }));
export const removeDevice = (f: Fetch, baseUrl: string, token: string, id: string) => run(f, `${base(baseUrl)}/v1/admin/devices/${encodeURIComponent(id)}`, { method: "DELETE" }, token, () => undefined);

/** The page and its nav link exist only in a build made with VITE_ADMIN_PAGE=1 (a public build has neither). */
export const adminPageEnabled = (env: { VITE_ADMIN_PAGE?: string }) => env.VITE_ADMIN_PAGE === "1";

/** The staged source video as a Blob (a <video> tag cannot send the Authorization header). Play it with URL.createObjectURL and revoke the URL when done. */
export const fetchStagedVideo = (f: Fetch, baseUrl: string, token: string, id: string) => run<Blob>(f, `${base(baseUrl)}/v1/admin/templates/${encodeURIComponent(id)}/video`, {}, token, (b) => b as Blob, true);
/** Takes ONE template out of the live list (registry and catalog). No video file is deleted; Publish puts it back. */
export const removeFromLive = (f: Fetch, baseUrl: string, token: string, id: string) => run(f, `${base(baseUrl)}/v1/admin/catalog/${encodeURIComponent(id)}`, { method: "DELETE" }, token, (b) => b.removed as { id: string; remaining: number; uploaded: boolean });
