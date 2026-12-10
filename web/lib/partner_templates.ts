// PARTNER TEMPLATES: a partner (an app holding an mtk_ key) registers its OWN template video once, then renders jobs with the returned template id and one or two photos.
//   POST   /v1/partner/templates        upload (multipart: video, title, faces, rights_confirmed=true, ...). Staged as `pending`.
//   GET    /v1/partner/templates[/id]   the key's own templates and their status (pending | approved | rejected)
//   DELETE /v1/partner/templates/<id>   remove one of the key's own templates
// It reuses the owner admin's staging and publish code (lib/admin_templates.ts, lib/admin_publish.ts): the same MP4/ffprobe checks (a real MP4, at most 10 s), the same visible AI label baked in,
// the same registry/catalog/bucket flow. What is different:
//   * the id is `pt_<partner key id>_<slug>` and the catalog entry carries `partner`, so the template is visible and usable ONLY with that key (lib/catalog.ts);
//   * the partner must declare `rights_confirmed=true` (it owns or is licensed to use the footage); the declaration and its time are stored with the template;
//   * limits per key (PARTNER_MAX_TEMPLATES, PARTNER_TEMPLATE_MAX_MB);
//   * approval: PARTNER_TEMPLATE_APPROVAL=manual (DEFAULT) keeps a new template `pending` until the owner publishes it (admin Publish = approve) or rejects it; =auto publishes straight away.
//     If auto-publishing fails the template simply stays `pending` for the owner.
// OFF by default: needs PARTNER_TEMPLATES_ENABLED=1 AND the owner admin (ADMIN_TEMPLATES_DIR + ADMIN_TOKEN_SHA256); otherwise every route answers the same 404 as an unknown path. No GPU, no spend: publishing only encodes one label.
import path from "node:path";
import { ApiError } from "./errors";
import { PARTNER_ID_RE, partnerTemplateId } from "./catalog";
import { publishTemplate, type PublishDeps } from "./admin_publish";
import { ADMIN_ID_RE, adminConfigFromEnv, deleteStaged, emptyState, ffprobeFacts, listStaged, locked, parseNewTemplate, readJson, stageTemplate, view, writeJsonAtomic, type AdminConfig, type Approval, type Probe, type StagedTemplate, type State } from "./admin_templates";

type Env = Record<string, string | undefined>;
export interface PartnerTemplateSettings { approval: "manual" | "auto"; maxTemplates: number; maxBytes: number }

const int = (raw: string | undefined, def: number, lo: number, hi: number): number => { const v = raw === undefined || raw.trim() === "" ? def : Number(raw); return Number.isInteger(v) && v >= lo && v <= hi ? v : def; };
export function partnerTemplateSettings(env: Env = process.env): PartnerTemplateSettings {
  return { approval: (env.PARTNER_TEMPLATE_APPROVAL ?? "").trim().toLowerCase() === "auto" ? "auto" : "manual",       // anything but the exact word "auto" is manual: fails closed
    maxTemplates: int(env.PARTNER_MAX_TEMPLATES, 20, 1, 500), maxBytes: int(env.PARTNER_TEMPLATE_MAX_MB, 100, 1, 200) * 1024 * 1024 };
}

const NOT_FOUND = () => new ApiError("NOT_FOUND", "no such template", 404, "No such template.");

/** The routes are OFF unless PARTNER_TEMPLATES_ENABLED=1 (the standard plan is that partners use the owner's templates), and need the owner admin. Off = the same 404 as an unknown path. */
export function partnerTemplatesConfig(env: Env = process.env): AdminConfig {
  const cfg = env.PARTNER_TEMPLATES_ENABLED === "1" ? adminConfigFromEnv(env) : null;
  if (!cfg) throw new ApiError("NOT_FOUND", "no such route", 404, "No such route.");
  return cfg;
}
const bad = (why: string) => new ApiError("INVALID_REQUEST", why, 400, "The template request is not valid: " + why);

/** What the partner sees of its template. No file hash, no storage detail. `usable` is true only when jobs may be submitted with it. */
export interface PartnerTemplateView { id: string; title: string; description: string; faces: 1 | 2; slot_labels: [string, string] | null; status: Approval; usable: boolean; reject_reason?: string; duration_s: number; width: number; height: number; created_at: string }
const toView = (t: StagedTemplate): PartnerTemplateView => ({ id: t.id, title: t.title, description: t.description, faces: t.faces, slot_labels: t.slot_labels, status: t.approval ?? "pending",
  usable: t.approval === "approved" && t.published, ...(t.reject_reason ? { reject_reason: t.reject_reason } : {}), duration_s: t.duration_s, width: t.width, height: t.height, created_at: t.uploaded_at });
const owned = (all: StagedTemplate[], keyId: string) => all.filter((t) => t.partner === keyId);

/** Parses the multipart form of POST /v1/partner/templates. Only: video, title, description, faces, slot_label_1, slot_label_2, rights_confirmed. The id is made by the server. */
export async function parsePartnerTemplate(fd: FormData, keyId: string, maxTemplates: number, maxBytes: number) {
  if (!PARTNER_ID_RE.test(keyId)) throw NOT_FOUND();
  let rights = false; const inner = new FormData(); const seen = new Set<string>();
  for (const [name, value] of fd.entries()) {
    if (name === "id" || name === "category") throw bad("unexpected field");
    if (name === "rights_confirmed") { if (seen.has(name) || typeof value !== "string") throw bad("unexpected or repeated field"); seen.add(name); rights = value.trim() === "true"; continue; }
    if (typeof value !== "string" && value.size > maxBytes) throw bad(`video too large (at most ${Math.floor(maxBytes / 1024 / 1024)} MB)`);
    inner.append(name, value as string | Blob);
  }
  if (!rights) throw new ApiError("CONSENT_NOT_CONFIRMED", "partner template rights declaration missing", 422, "Please confirm that you own this video or are licensed to use it (rights_confirmed=true).");
  const n = await parseNewTemplate(inner);                                       // video checks, title, faces, slot labels (duplicates / unknown fields refused there)
  const slug = n.id && n.id !== "" ? n.id.slice(0, 28).replace(/_+$/, "") : "";
  const id = partnerTemplateId(keyId, slug);
  if (!slug || !ADMIN_ID_RE.test(id)) throw bad("the title must contain letters or digits");
  return { ...n, id, category: "general", partner: { keyId, maxTemplates } };
}

export interface SubmitOptions { settings?: PartnerTemplateSettings; probe?: Probe; publish?: PublishDeps }

/** Stages the partner's template and, in `auto` mode, publishes it at once. Returns the partner's view (`status` pending when it waits for the owner). */
export async function submitPartnerTemplate(cfg: AdminConfig, keyId: string, fd: FormData, o: SubmitOptions = {}): Promise<PartnerTemplateView> {
  const settings = o.settings ?? partnerTemplateSettings();
  const n = await parsePartnerTemplate(fd, keyId, settings.maxTemplates, settings.maxBytes);
  const staged = await stageTemplate(cfg, n, o.probe ?? ffprobeFacts(cfg.ffprobe));
  if (settings.approval === "auto") {
    try { await publishTemplate(cfg, staged.id, { probe: o.probe, ...o.publish }); }
    catch (e) { console.warn(`partner_template_autopublish_failed id=${staged.id} reason=${e instanceof ApiError ? e.detail : "error"}`); }    // stays pending: the owner can publish it from the admin
  }
  const now = (await listStaged(cfg)).find((t) => t.id === staged.id);
  console.info(`partner_template_submitted id=${staged.id} status=${now?.approval ?? "pending"}`);
  return toView(now ?? staged);
}

export async function listPartnerTemplates(cfg: AdminConfig, keyId: string): Promise<PartnerTemplateView[]> { return owned(await listStaged(cfg), keyId).map(toView); }
export async function getPartnerTemplate(cfg: AdminConfig, keyId: string, id: string): Promise<PartnerTemplateView> {
  const t = ADMIN_ID_RE.test(id) ? owned(await listStaged(cfg), keyId).find((x) => x.id === id) : undefined;
  if (!t) throw NOT_FOUND();                                                   // another partner's id answers exactly like an unknown one
  return toView(t);
}

/** Removes one of the key's own templates. A published one is first hidden from the catalog (so no new job can use it) and the staged source video is deleted. The labelled copy in the bucket is
 *  left for the owner to clean up (the same rule as the owner's delete). Jobs already running are not affected. */
export async function deletePartnerTemplate(cfg: AdminConfig, keyId: string, id: string): Promise<void> {
  await getPartnerTemplate(cfg, keyId, id);                                    // 404 unless it is this key's
  await locked(async () => {
    const catFile = path.join(cfg.dir, "published", "catalog.json");
    const cat = await readJson<{ _note?: string; templates: Record<string, Record<string, unknown>> } | null>(catFile, null);
    if (cat?.templates?.[id]) { cat.templates[id] = { ...cat.templates[id], listed: false }; await writeJsonAtomic(catFile, cat); }
  });
  await deleteStaged(cfg, id);
}

/** OWNER: reject a pending partner template with a short reason the partner can read. Approving is the normal admin Publish. */
export function rejectPartnerTemplate(cfg: AdminConfig, id: string, reason: unknown): Promise<PartnerTemplateView> {
  return locked(async () => {
    if (!ADMIN_ID_RE.test(id)) throw NOT_FOUND();
    const stateFile = path.join(cfg.dir, "state.json");
    const st = await readJson<State>(stateFile, emptyState());
    const c = st.custom?.[id];
    if (!c?.partner || !st.entries[id]?.upload || (st.deleted ?? []).includes(id)) throw NOT_FOUND();
    if (c.approval === "approved") throw new ApiError("INVALID_REQUEST", "already approved", 409, "This template is already approved and live. Delete it instead.");
    const why = typeof reason === "string" ? reason.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, 200) : "";
    c.approval = "rejected"; c.reject_reason = why || "Not accepted.";
    await writeJsonAtomic(stateFile, st);
    console.info(`partner_template_rejected id=${id}`);
    const t = view(id, st); if (!t) throw NOT_FOUND();
    return toView(t);
  });
}
