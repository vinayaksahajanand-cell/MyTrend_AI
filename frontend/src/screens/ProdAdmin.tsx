import { useState } from "react";
import { API_BASE as APP_API_BASE } from "../api.ts";

import { fetchStagedVideo, listDevices, removeDevice, type AdminDevice, AdminApiError, createPartner, deleteStaged, listPartners, listPublished, listStaged, publishTemplate, removeFromLive, rejectTemplate, setSlotLabels, revokePartner, setFaceSelection, setRenderSettings, setSegments, stageTemplate, type FaceSelection, type SegmentPart, type Partner, type RenderSettings, type PublishedList, type StagedTemplate } from "../adminApi.ts";
import { NEW_CATEGORY, categoryChoices, categoryLabel, slugCategory } from "../categories.ts";

// The admin page may talk to a different API than the rest of the app (VITE_ADMIN_API_BASE_URL, e.g. the production server) while Templates and My videos keep using the local one. Without it, both use VITE_API_BASE_URL.
const API_BASE = (import.meta.env.VITE_ADMIN_API_BASE_URL as string | undefined)?.trim() || APP_API_BASE;

// OWNER-ONLY page for the PRODUCTION API (route #/prod-admin, built only with VITE_ADMIN_PAGE=1). Add a template, then Publish it: the server adds the AI label, updates the registry and uploads to the bucket.
// The owner token lives in this component's memory only: reload or close the tab and it is gone.
const mb = (n: number) => `${(n / 1048576).toFixed(1)} MB`;


/** Render settings of ONE template: mask, mask blur and padding, detector score, face enhancer. Saved on their own; they apply at the next Publish. */
function RenderForm({ t, busy, onSave }: { t: StagedTemplate; busy: boolean; onSave: (r: RenderSettings) => void }) {
  const cur: RenderSettings = t.render_settings ?? { mask: "box" };
  const [mask, setMask] = useState<RenderSettings["mask"]>(cur.mask);
  const [blur, setBlur] = useState(cur.mask_blur === undefined ? "" : String(cur.mask_blur));
  const [pad, setPad] = useState((cur.mask_padding ?? [0, 0, 0, 0]).map(String));
  const [padOn, setPadOn] = useState(!!cur.mask_padding);
  const [score, setScore] = useState(cur.detector_score === undefined ? "" : String(cur.detector_score));
  const [enh, setEnh] = useState(!!cur.enhancer);
  const [blend, setBlend] = useState(String(cur.enhancer?.blend ?? 80));
  const next: RenderSettings = { mask, ...(blur !== "" ? { mask_blur: Number(blur) } : {}), ...(padOn ? { mask_padding: pad.map(Number) as [number, number, number, number] } : {}),
    ...(score !== "" ? { detector_score: Number(score) } : {}), ...(enh ? { enhancer: { model: "gfpgan_1.4" as const, blend: Number(blend) } } : {}) };
  const dirty = JSON.stringify(next) !== JSON.stringify(cur);
  const num = (v: string, set: (x: string) => void, extra: object) => <input type="number" value={v} onChange={(e) => set(e.target.value)} style={{ width: "4.5em" }} {...extra} />;
  return <details className="render-form" data-testid={`render-${t.id}`}>
    <summary className="small">Render settings{dirty ? " (unsaved)" : cur.mask !== "box" || cur.mask_blur !== undefined || cur.mask_padding || cur.detector_score !== undefined || cur.enhancer ? " (custom)" : ""}</summary>
    <label className="small">Mask <select value={mask} onChange={(e) => setMask(e.target.value as RenderSettings["mask"])}>
      <option value="box">Box (default)</option><option value="occlusion">Occlusion (keeps hands and hair in front of the face)</option>
      <option value="region">Region, no lips (for kissing scenes; needs the new worker)</option>
      <option value="occlusion_many">Occlusion: many (only for hands with motion blur; needs the 2026-12-16 worker image)</option></select></label>
    <label className="small">Mask blur (0 to 1, empty = default 0.3) {num(blur, setBlur, { min: 0, max: 1, step: 0.05 })}</label>
    <label className="small"><input type="checkbox" checked={padOn} onChange={(e) => setPadOn(e.target.checked)} /> Mask padding % (top, right, bottom, left)</label>
    {padOn && <span className="small">{pad.map((v, i) => <span key={i}>{num(v, (x) => setPad((p) => p.map((q, j) => (j === i ? x : q))), { min: 0, max: 100, step: 1 })} </span>)}</span>}
    <label className="small">Face detector score (0.1 to 0.9, empty = default 0.5; lower finds more turned faces) {num(score, setScore, { min: 0.1, max: 0.9, step: 0.05 })}</label>
    <label className="small"><input type="checkbox" checked={enh} onChange={(e) => setEnh(e.target.checked)} /> Face enhancer (GFPGAN 1.4), strength {num(blend, setBlend, { min: 1, max: 100, step: 1 })}</label>
    {enh && t.faces === 2 && <p className="muted small">A duo enhancer needs the new worker, and <code>ADMIN_WORKER_FACE_SLOT_MODE=1</code> on this server.</p>}
    <button disabled={busy || !dirty} onClick={() => onSave(next)}>Save</button>
  </details>;
}

const hasReference = (s: FaceSelection): s is Extract<FaceSelection, { reference_frame: number }> => s.mode === "reference" || s.mode === "position_reference";

/** Face selection of ONE two-person template (how the worker picks each person's face). Saved on its own; it applies at the next Publish. */
function FaceSelect({ t, busy, onSave }: { t: StagedTemplate; busy: boolean; onSave: (sel: FaceSelection) => void }) {
  const cur: FaceSelection = t.face_selection ?? { mode: "default" };
  const [mode, setMode] = useState<FaceSelection["mode"]>(cur.mode);
  const [frame, setFrame] = useState(String(hasReference(cur) ? cur.reference_frame : 0));
  const [dist, setDist] = useState(String(hasReference(cur) ? cur.distance : 0.3));
  const sel: FaceSelection = mode === "reference" || mode === "position_reference" ? { mode, reference_frame: Number(frame), distance: Number(dist) } : { mode };
  const pick = (m: FaceSelection["mode"]) => { setMode(m); if (m === "position_reference" && dist === "0.3") setDist("0.25"); };
  const dirty = JSON.stringify(sel) !== JSON.stringify(cur);
  return <div className="face-select" data-testid={`face-${t.id}`}>
    <select value={mode} onChange={(e) => pick(e.target.value as FaceSelection["mode"])} aria-label="Face selection">
      <option value="default">Default (follow the face)</option>
      <option value="position">Left / right position (for turned faces)</option>
      <option value="position_reference">Position + tight reference for photo 2 (kissing clips)</option>
      <option value="reference">Tuned reference frame</option>
    </select>
    {(mode === "reference" || mode === "position_reference") && <span className="small"> frame <input type="number" min={0} max={100000} step={1} value={frame} onChange={(e) => setFrame(e.target.value)} style={{ width: "5em" }} /> distance <input type="number" min={0.05} max={1} step={0.05} value={dist} onChange={(e) => setDist(e.target.value)} style={{ width: "4.5em" }} /></span>}
    {(mode === "position" || mode === "position_reference") && <p className="muted small">Needs the worker built on or after 2026-12-10, and <code>ADMIN_WORKER_FACE_SLOT_MODE=1</code> on this server.</p>}
    {mode === "position_reference" && <p className="muted small">Photo 1 goes on the left face in every frame. Photo 2 goes only on a face that still looks like the right person at the reference frame (distance 0.25 is a good start; pick a frame where his face is clear). If his face is not found in a frame, he stays the original face there and photo 2 never lands on the left person.</p>}
    <button disabled={busy || !dirty} onClick={() => onSave(sel)}>Save</button>
  </div>;
}

type PartDraft = { start: string; mask: SegmentPart["mask"]; mode: FaceSelection["mode"]; frame: string; dist: string; swap: boolean; enh: boolean; blend: string };
const draftOf = (p: SegmentPart): PartDraft => ({ start: String(p.start), mask: p.mask, mode: p.face_selection?.mode ?? "default", frame: String(p.face_selection && hasReference(p.face_selection) ? p.face_selection.reference_frame : 0),
  dist: String(p.face_selection && hasReference(p.face_selection) ? p.face_selection.distance : 0.3), swap: !!(p.face_selection && p.face_selection.mode !== "default" && p.face_selection.swap), enh: !!p.enhancer, blend: String(p.enhancer?.blend ?? 50) });
const partOf = (d: PartDraft, faces: 1 | 2): SegmentPart => ({ start: Number(d.start), mask: d.mask,
  ...(faces === 2 ? { face_selection: (d.mode === "reference" || d.mode === "position_reference" ? { mode: d.mode, reference_frame: Number(d.frame), distance: Number(d.dist), ...(d.swap ? { swap: true } : {}) } : d.mode === "position" ? { mode: "position" as const, ...(d.swap ? { swap: true } : {}) } : { mode: "default" as const }) as FaceSelection } : {}),
  enhancer: d.enh ? { model: "gfpgan_1.4" as const, blend: Number(d.blend) } : null });

/** PARTS of ONE template: each stretch of frames gets its own face selection, mask and enhancer (for example a front-facing part and a turned / kissing part). Saved on their own; they apply at the next Publish. */
function PartsForm({ t, busy, onSave }: { t: StagedTemplate; busy: boolean; onSave: (parts: SegmentPart[]) => void }) {
  const cur = t.segments ?? [];
  const [drafts, setDrafts] = useState<PartDraft[]>(cur.map(draftOf));
  const next = drafts.map((d) => partOf(d, t.faces));
  const dirty = JSON.stringify(next) !== JSON.stringify(cur);
  const set = (i: number, patch: Partial<PartDraft>) => setDrafts((ds) => ds.map((d, j) => (j === i ? { ...d, ...patch } : d)));
  const blank = (start: number): PartDraft => ({ start: String(start), mask: "box", mode: "default", frame: "0", dist: "0.3", swap: false, enh: false, blend: "50" });
  const add = () => setDrafts((ds) => (ds.length === 0 ? [blank(0), blank(Math.max(6, Math.round((t.frames ?? 60) / 2)))] : [...ds, blank(Number(ds[ds.length - 1].start) + 12)]));
  const lastEnd = t.frames ?? "the last frame";
  return <details className="parts-form" data-testid={`parts-${t.id}`}>
    <summary className="small">Parts{dirty ? " (unsaved)" : cur.length ? ` (${cur.length} parts)` : " (none)"}</summary>
    <p className="muted small">Use parts when one setting cannot suit the whole clip, for example front-facing frames first and a turned or kissing stretch after. Each part runs from its start frame to the next part's start; the last part runs to the end{t.frames ? ` (${t.frames} frames at ${t.fps} fps)` : ""}. Each part needs at least 6 frames. Parts need the new worker and <code>ADMIN_WORKER_SEGMENTS=1</code> on this server.</p>
    {drafts.map((d, i) => <div key={i} className="part-row small" data-testid={`part-${t.id}-${i}`}>
      <strong>Part {i + 1}</strong> from frame <input type="number" min={0} step={1} value={d.start} disabled={i === 0} onChange={(e) => set(i, { start: e.target.value })} style={{ width: "5em" }} aria-label={`Part ${i + 1} start frame`} /> to {i + 1 < drafts.length ? `frame ${drafts[i + 1].start}` : `${lastEnd}`}
      <label> Mask <select value={d.mask} onChange={(e) => set(i, { mask: e.target.value as SegmentPart["mask"] })} aria-label={`Part ${i + 1} mask`}>
        <option value="box">Box</option><option value="occlusion">Occlusion</option><option value="region">Region, no lips</option><option value="occlusion_many">Occlusion: many (motion-blurred hands)</option></select></label>
      {t.faces === 2 && <label> Faces <select value={d.mode} onChange={(e) => { const m = e.target.value as FaceSelection["mode"]; set(i, { mode: m, ...(m === "position_reference" && d.dist === "0.3" ? { dist: "0.25" } : {}) }); }} aria-label={`Part ${i + 1} face selection`}>
        <option value="default">Default</option><option value="position">Left / right position</option><option value="position_reference">Position + tight reference for photo 2</option><option value="reference">Tuned reference</option></select></label>}
      {t.faces === 2 && (d.mode === "reference" || d.mode === "position_reference") && <span> frame <input type="number" min={0} max={100000} step={1} value={d.frame} onChange={(e) => set(i, { frame: e.target.value })} style={{ width: "5em" }} /> distance <input type="number" min={0.05} max={1} step={0.05} value={d.dist} onChange={(e) => set(i, { dist: e.target.value })} style={{ width: "4.5em" }} /></span>}
      {t.faces === 2 && d.mode !== "default" && <label title="Use when the people stand on the opposite sides from another part, so the same photo stays on the same person"> <input type="checkbox" checked={d.swap} onChange={(e) => set(i, { swap: e.target.checked })} /> Swap photos (photo 1 on the other person)</label>}
      <label> <input type="checkbox" checked={d.enh} onChange={(e) => set(i, { enh: e.target.checked })} /> Enhancer</label>
      {d.enh && <input type="number" min={1} max={100} step={1} value={d.blend} onChange={(e) => set(i, { blend: e.target.value })} style={{ width: "4em" }} aria-label={`Part ${i + 1} enhancer strength`} />}
      {drafts.length > 2 && i > 0 && <button className="link" onClick={() => setDrafts((ds) => ds.filter((_, j) => j !== i))}>Remove</button>}
    </div>)}
    <button disabled={busy || drafts.length >= 6} onClick={add}>{drafts.length === 0 ? "Split into parts" : "Add a part"}</button>
    <button disabled={busy || !dirty || drafts.length === 1} onClick={() => onSave(next)}>Save parts</button>
    {cur.length > 0 && <button className="link" disabled={busy} onClick={() => onSave([])}>Remove all parts</button>}
  </details>;
}
type Who = "Person" | "Woman" | "Man";
const WHO: Who[] = ["Person", "Woman", "Man"];
const whoOf = (label: string | undefined, side: "left" | "right"): Who => (WHO.find((w) => label === `${w} on the ${side}`) ?? "Person");
/** Who is on each side of ONE two-person template, as the owner sees it (the owner decides; nothing is guessed from faces). Shown to users as the photo slot titles. Saved on its own; a live template updates at once. */
function WhoIsWho({ t, busy, onSave }: { t: StagedTemplate; busy: boolean; onSave: (labels: [string, string]) => void }) {
  const [l, setL] = useState<Who>(whoOf(t.slot_labels?.[0], "left"));
  const [r, setR] = useState<Who>(whoOf(t.slot_labels?.[1], "right"));
  const custom = !!t.slot_labels && !(WHO.some((w) => t.slot_labels![0] === `${w} on the left`) && WHO.some((w) => t.slot_labels![1] === `${w} on the right`));
  const next: [string, string] = [`${l} on the left`, `${r} on the right`];
  const dirty = next[0] !== t.slot_labels?.[0] || next[1] !== t.slot_labels?.[1];
  return <div className="face-select" data-testid={`who-${t.id}`}>
    <span className="small">Left is <select value={l} onChange={(e) => setL(e.target.value as Who)} aria-label="Who is on the left">{WHO.map((w) => <option key={w}>{w}</option>)}</select> and right is <select value={r} onChange={(e) => setR(e.target.value as Who)} aria-label="Who is on the right">{WHO.map((w) => <option key={w}>{w}</option>)}</select></span>
    <button disabled={busy || !dirty} onClick={() => onSave(next)}>Save</button>
    {custom && <p className="muted small">Custom labels are set; saving replaces them.</p>}
  </div>;
}
export function ProdAdmin() {
  const [token, setToken] = useState("");
  const [rows, setRows] = useState<StagedTemplate[] | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [partners, setPartners] = useState<Partner[] | null>(null);
  const [live, setLive] = useState<PublishedList | null | undefined>(undefined);        // undefined = not loaded, null = this API has no such call yet
  const [liveTab, setLiveTab] = useState<"all" | "private" | "main">("private");
  const [newKey, setNewKey] = useState<{ name: string; key: string } | null>(null);
  const [faces, setFaces] = useState<1 | 2>(1);
  const [cat, setCat] = useState("general");                  // a category id, or NEW_CATEGORY while the owner types a new one
  const [newCat, setNewCat] = useState("");
  const choices = categoryChoices((rows ?? []).map((r) => r.category));
  const category = cat === NEW_CATEGORY ? slugCategory(newCat) : cat;
  const [player, setPlayer] = useState<{ id: string; title: string; url: string } | null>(null);   // staged video being previewed (a blob: URL made from the owner-only download)
  function closePlayer() { setPlayer((p) => { if (p) URL.revokeObjectURL(p.url); return null; }); }
  function onPreview(id: string, title: string) {
    guard("Preview", async () => { const blob = await fetchStagedVideo(fetch, API_BASE, token, id); closePlayer(); setPlayer({ id, title, url: URL.createObjectURL(blob) }); });
  }
  const [devs, setDevs] = useState<{ max: number; devices: AdminDevice[] } | null>(null);

  async function guard(label: string, fn: () => Promise<void>) {
    setBusy(true); setMsg(null);
    try { await fn(); } catch (e) { setMsg({ ok: false, text: `${label} failed: ${e instanceof AdminApiError ? e.message : String((e as Error)?.message || e)}` }); }
    setBusy(false);
  }
  const refresh = () => guard("Load", async () => {
    setRows(await listStaged(fetch, API_BASE, token));
    try { setDevs(await listDevices(fetch, API_BASE, token)); } catch { setDevs(null); }
    try { setLive(await listPublished(fetch, API_BASE, token)); } catch { setLive(null); }
    try { setPartners(await listPartners(fetch, API_BASE, token)); } catch (e) { setPartners(e instanceof AdminApiError && e.status === 404 ? null : []); }   // 404 = PARTNER_KEYS_PATH not set on the API: the section stays hidden
  });
  function onAddUser(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget; const d = new FormData(form); const name = String(d.get("name") || "").trim(); const expires = String(d.get("expires") || ""); const cats = String(d.get("categories") || "").trim();
    guard("Add API user", async () => {
      const r = await createPartner(fetch, API_BASE, token, name, expires || undefined, cats || undefined);
      setNewKey({ name: r.partner.name, key: r.key }); setMsg({ ok: true, text: `Created API user "${r.partner.name}". Copy the key below now.` });
      form.reset(); setPartners(await listPartners(fetch, API_BASE, token));
    });
  }
  function onRevoke(p: Partner) {
    if (!confirm(`Revoke "${p.name}" (${p.id})? Its key stops working on the next request.`)) return;
    guard("Revoke", async () => { await revokePartner(fetch, API_BASE, token, p.id); setMsg({ ok: true, text: `Revoked ${p.id}.` }); setPartners(await listPartners(fetch, API_BASE, token)); });
  }

  function onAdd(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget; const d = new FormData(form); const video = d.get("video");
    if (!(video instanceof File) || !video.size) { setMsg({ ok: false, text: "Choose an MP4 file." }); return; }
    if (!category) { setMsg({ ok: false, text: "Type a name for the new category (letters and digits)." }); return; }
    const a = String(d.get("slot1") || "").trim(), b = String(d.get("slot2") || "").trim();
    guard("Add", async () => {
      const t = await stageTemplate(fetch, API_BASE, token, { video, title: String(d.get("title") || "").trim(), description: String(d.get("description") || "").trim(), category, faces,
        slotLabels: faces === 2 && a && b ? [a, b] : null });
      setMsg({ ok: true, text: `Added "${t.title}" as ${t.id}${t.category !== "general" ? ` in "${categoryLabel(t.category)}"` : ""}. Click Publish in the list to show it to users.` });
      form.reset(); setFaces(1); setCat(t.category); setNewCat(""); setRows(await listStaged(fetch, API_BASE, token));       // the new category is now in the list and stays selected for the next upload
    });
  }
  function onFaceSave(t: StagedTemplate, sel: FaceSelection) {
    guard("Save face selection", async () => {
      const u = await setFaceSelection(fetch, API_BASE, token, t.id, sel);
      setRows((rs) => (rs ?? []).map((r) => (r.id === u.id ? u : r)));
      setMsg({ ok: true, text: `Saved the face selection for ${t.id}. Click Publish (again) to apply it to users.` });
    });
  }
  function onWhoSave(t: StagedTemplate, labels: [string, string]) {
    guard("Save who is who", async () => {
      const u = await setSlotLabels(fetch, API_BASE, token, t.id, labels);
      setRows((rs) => (rs ?? []).map((r) => (r.id === u.id ? u : r)));
      setMsg({ ok: true, text: `Saved: ${u.slot_labels?.join(" / ")}. ${t.published ? "Users see it now." : "It shows to users once the template is published."}` });
    });
  }
  function onRenderSave(t: StagedTemplate, r: RenderSettings) {
    guard("Save render settings", async () => {
      const u = await setRenderSettings(fetch, API_BASE, token, t.id, r);
      setRows((rs) => (rs ?? []).map((x) => (x.id === u.id ? u : x)));
      setMsg({ ok: true, text: `Saved the render settings for ${t.id}. Click Publish (again) to apply them to users.` });
    });
  }
  function onPartsSave(t: StagedTemplate, parts: SegmentPart[]) {
    guard("Save parts", async () => {
      const u = await setSegments(fetch, API_BASE, token, t.id, parts);
      setRows((rs) => (rs ?? []).map((x) => (x.id === u.id ? u : x)));
      setMsg({ ok: true, text: parts.length ? `Saved ${parts.length} parts for ${t.id}. Click Publish (again) to apply them to users.` : `Removed the parts of ${t.id}. Click Publish (again) to apply it to users.` });
    });
  }
  function onPublish(t: StagedTemplate) {
    if (!confirm(`Publish "${t.title}" (${t.id})? It is uploaded to the bucket and shown to users. This takes about a minute.`)) return;
    guard("Publish", async () => {
      setMsg({ ok: true, text: `Publishing ${t.id}... please wait, do not close this page.` });
      const r = await publishTemplate(fetch, API_BASE, token, t.id);
      setMsg({ ok: true, text: r.publish.uploaded ? `Published ${t.id}. Users see it now.` : `Prepared ${t.id}, but NOT uploaded: the server has no S3_* settings, so the worker cannot use it yet.` });
      setRows(await listStaged(fetch, API_BASE, token));
    });
  }
  function onRemoveLive(id: string, title: string) {
    if (!confirm(`Remove "${title}" (${id}) from the live list? Users stop seeing it. No video file is deleted, and Publish puts it back.`)) return;
    guard("Remove from live", async () => {
      const r = await removeFromLive(fetch, API_BASE, token, id);
      setMsg({ ok: true, text: `Removed ${id} from the live list (${r.remaining} still live).` });
      setRows(await listStaged(fetch, API_BASE, token)); setLive(await listPublished(fetch, API_BASE, token));
    });
  }
  function onReject(t: StagedTemplate) {
    const reason = prompt(`Reject the partner template "${t.title}" (${t.id})? Write a short reason the partner will see:`, "");
    if (reason === null) return;
    guard("Reject", async () => { await rejectTemplate(fetch, API_BASE, token, t.id, reason); setMsg({ ok: true, text: `Rejected ${t.id}.` }); setRows(await listStaged(fetch, API_BASE, token)); });
  }
  function onDelete(t: StagedTemplate) {
    if (!confirm(`Delete the staged template "${t.title}" (${t.id})? A published copy stays live.`)) return;
    guard("Delete", async () => { await deleteStaged(fetch, API_BASE, token, t.id); setMsg({ ok: true, text: `Deleted ${t.id}.` }); setRows(await listStaged(fetch, API_BASE, token)); });
  }

  return (
    <section className="adm" data-testid="prod-admin">
      <header className="page-head">
        <h1>Template admin <span className="pill ok">owner only</span></h1>
        <p className="muted">Talks to <code>{API_BASE}</code>. Add a source video (MP4, up to 15 s), then press <strong>Publish</strong>: the server adds the AI label, updates the template list and uploads it to the bucket. Look at the video yourself first: there is no automatic face check.</p>
      </header>
      <div className="card token-row">
        <input type="password" autoComplete="off" placeholder="Owner token (kept in memory only)" value={token} onChange={(e) => setToken(e.target.value)} data-testid="prod-token" />
        <button className="primary" disabled={busy || !token.trim()} onClick={refresh}>{rows ? "Reload" : "Connect"}</button>
        {rows && <button className="link" onClick={() => { setToken(""); setRows(null); setLive(undefined); setPartners(null); setNewKey(null); setMsg(null); }}>Forget token</button>}
      </div>
      {msg && <p className={`notice ${msg.ok ? "ok" : "bad"}`} role="status">{msg.text}</p>}
      {rows && <>
        <form onSubmit={onAdd} data-testid="prod-add" className="card form-card">
          <h2>Add a template</h2>
          <div className="fields">
            <label>Title <input name="title" required maxLength={80} placeholder="e.g. Rooftop dance" /></label>
            <label>Description <input name="description" maxLength={300} placeholder="One short line users will see" /></label>
            <label>Category <select name="category" value={cat} onChange={(e) => setCat(e.target.value)}>
              {choices.map((c) => <option key={c} value={c}>{categoryLabel(c)}</option>)}
              <option value={NEW_CATEGORY}>+ New category...</option>
            </select>
              <span className="hint">{cat === "romance_kissing" ? "This one goes to the private 18+ tab." : "Pick one, or create your own."}</span></label>
            {cat === NEW_CATEGORY && <label>New category name <input required maxLength={40} value={newCat} onChange={(e) => setNewCat(e.target.value)} placeholder="e.g. festival wishes" data-testid="prod-newcat" autoFocus />
              <span className="hint">Saved as <code>{slugCategory(newCat) || "..."}</code>. It appears as a filter in the app as soon as a template uses it.</span></label>}
            <label>People in the template <select value={faces} onChange={(e) => setFaces(e.target.value === "2" ? 2 : 1)}><option value="1">1 (solo)</option><option value="2">2 (duo)</option></select></label>
            {faces === 2 && <><label>Person 1 label <input name="slot1" maxLength={40} placeholder="Person on the left" /></label><label>Person 2 label <input name="slot2" maxLength={40} placeholder="Person on the right" /></label></>}
            <label className="wide">Video (MP4, 9:16, up to 15 s) <input name="video" type="file" accept=".mp4,video/mp4" required /></label>
          </div>
          <button className="primary" disabled={busy || (cat === NEW_CATEGORY && !category)}>{busy ? "Working..." : "Add template"}</button>
        </form>
        <p className="muted small">{rows.length} staged template{rows.length === 1 ? "" : "s"}.</p>
        {rows.length > 0 && <table className="adm-table"><thead><tr><th>Template</th><th>People</th><th>Length</th><th>File</th><th>Validation</th><th /></tr></thead><tbody>
          {rows.map((t) => <tr key={t.id}>
            <td><strong>{t.title}</strong><br /><code>{t.id}</code><br /><span className="pill cat">{categoryLabel(t.category)}</span>{t.partner && <><br /><span className="pill warn" title="Registered by a partner key: private to that key">partner {t.partner}</span></>}</td>
            <td>{t.faces}{t.slot_labels && <><br /><span className="muted small">{t.slot_labels.join(" / ")}</span></>}{t.faces === 2 && <WhoIsWho key={t.id + JSON.stringify(t.slot_labels ?? null)} t={t} busy={busy} onSave={(labels) => onWhoSave(t, labels)} />}{t.faces === 2 && <FaceSelect key={t.id + JSON.stringify(t.face_selection ?? null)} t={t} busy={busy} onSave={(sel) => onFaceSave(t, sel)} />}<RenderForm key={t.id + JSON.stringify(t.render_settings ?? null)} t={t} busy={busy} onSave={(r) => onRenderSave(t, r)} /><PartsForm key={t.id + JSON.stringify(t.segments ?? null)} t={t} busy={busy} onSave={(parts) => onPartsSave(t, parts)} /></td>
            <td>{t.duration_s}s<br /><span className="muted small">{t.width}x{t.height}</span></td>
            <td>{mb(t.size_bytes)}<br /><span className="sha">{t.sha256.slice(0, 16)}</span></td>
            <td><span className={`pill ${t.validation === "pass" ? "ok" : "warn"}`}>{t.validation.replace("_", " ")}</span> <span className={`pill ${t.published ? "ok" : "warn"}`}>{t.published ? "published" : "not published"}</span>{t.approval && <> <span className={`pill ${t.approval === "approved" ? "ok" : "warn"}`}>{t.approval}</span></>}{t.reject_reason && <><br /><span className="muted small">{t.reject_reason}</span></>}</td>
            <td><button className="link" disabled={busy} onClick={() => onPreview(t.id, t.title)}>Preview</button> <button disabled={busy} onClick={() => onPublish(t)}>{t.partner && t.approval !== "approved" ? "Approve & publish" : t.published ? "Publish again" : "Publish"}</button> {t.partner && t.approval === "pending" && <button className="link" disabled={busy} onClick={() => onReject(t)}>Reject</button>} <button className="link" disabled={busy} onClick={() => onDelete(t)}>Delete</button></td>
          </tr>)}
        </tbody></table>}
        {player && <div data-testid="prod-player" className="adm-section">
          <p><strong>{player.title}</strong> <code>{player.id}</code> <span className="muted small">source video, before the AI label is added</span> <button className="link" onClick={closePlayer}>Close</button></p>
          <video src={player.url} controls autoPlay loop playsInline style={{ maxHeight: 420, maxWidth: "100%", borderRadius: 8, background: "#000" }} />
        </div>}
      </>}
      {rows && live !== undefined && <section data-testid="prod-live" className="adm-section">
        <h2>Published (live) templates <span className="muted small">({live ? live.templates.length : 0})</span></h2>
        {live === null ? <p className="muted small">This API does not have the published-templates call yet (it needs the latest version).</p> : <>
          <p className="muted small">What this API serves to apps right now. Private = the 18+ tab (romance and kissing).{" "}
            {(["private", "main", "all"] as const).map((k) => <button key={k} className="link" style={{ fontWeight: liveTab === k ? 700 : 400, marginRight: 8 }} onClick={() => setLiveTab(k)}>{k === "all" ? "All" : k === "private" ? "Private" : "Main"} ({k === "all" ? live.templates.length : live.templates.filter((t) => t.section === k).length})</button>)}</p>
          {live.templates.filter((t) => liveTab === "all" || t.section === liveTab).length === 0 ? <p className="muted small">None published here yet.</p> :
            <table className="adm-table"><thead><tr><th>Template</th><th>Tab</th><th>People</th><th>Length</th><th>Preview</th></tr></thead><tbody>
              {live.templates.filter((t) => liveTab === "all" || t.section === liveTab).map((t) => <tr key={t.id}>
                <td><strong>{t.title}</strong><br /><code>{t.id}</code></td>
                <td>{t.section}{t.private_category && <><br /><span className="muted small">{t.private_category}</span></>}</td>
                <td>{t.faces}{t.slot_labels && <><br /><span className="muted small">{t.slot_labels.join(" / ")}</span></>}</td>
                <td>{t.duration_s}s<br /><span className="muted small">{t.width}x{t.height}</span></td>
                <td>{t.preview_url ? <a href={t.preview_url} target="_blank" rel="noreferrer">preview</a> : <span className="muted small">no public preview</span>}{rows.some((r) => r.id === t.id) && <> <button className="link" disabled={busy} onClick={() => onPreview(t.id, t.title)}>Play</button></>} <button className="link" disabled={busy} onClick={() => onRemoveLive(t.id, t.title)}>Remove from live</button></td>
              </tr>)}
            </tbody></table>}
          {live.withheld.length > 0 && <p className="muted small">Withheld by the production review (not shown to apps): {live.withheld.map((w) => `${w.id} (${w.reasons.join("; ")})`).join(", ")}</p>}
        </>}
      </section>}
      {rows && devs && devs.max > 0 && <section data-testid="prod-devices" className="adm-section">
        <h2>Devices <span className="muted small">({devs.devices.length} of {devs.max} used)</span></h2>
        <p className="muted small">The owner token works on the first {devs.max} devices that use it. Remove one to free a slot for another device.</p>
        <table className="adm-table"><thead><tr><th>Device</th><th>First seen</th><th>Last seen</th><th /></tr></thead><tbody>
          {devs.devices.map((d) => <tr key={d.id}><td><strong>{d.label}</strong> <code>{d.id}</code> {d.current && <span className="pill ok">this device</span>}</td><td>{d.first_seen.slice(0, 16).replace("T", " ")}</td><td>{d.last_seen.slice(0, 16).replace("T", " ")}</td>
            <td>{!d.current && <button className="link" disabled={busy} onClick={() => guard("Remove device", async () => { await removeDevice(fetch, API_BASE, token, d.id); setMsg({ ok: true, text: "Device removed." }); setDevs(await listDevices(fetch, API_BASE, token)); })}>Remove</button>}</td></tr>)}
        </tbody></table>
      </section>}
      {rows && partners && <section data-testid="prod-users" className="adm-section">
        <h2>API users</h2>
        <p className="muted small">An API user is a partner app that calls this API from its own server with a key (<code>mtk_...</code>) plus an <code>X-Mytrend-End-User</code> header. People who sign up in the app are managed in Supabase, not here.</p>
        <form onSubmit={onAddUser} className="card form-card">
          <h2>Add an API user</h2>
          <div className="fields">
            <label>Name <input name="name" required maxLength={80} placeholder="e.g. Acme app" /></label>
            <label>Expires (optional) <input name="expires" type="date" /></label>
            <label>Only these categories (optional) <input name="categories" placeholder="e.g. romance_kissing, dance (empty = all)" /></label>
          </div>
          <button className="primary" disabled={busy}>Create key</button>
        </form>
        {newKey && <div role="alert" className="notice warn keybox" data-testid="prod-newkey">
          <strong>Key for {newKey.name}. Copy it now: it is not stored and cannot be shown again.</strong>
          <code>{newKey.key}</code>
          <div><button className="primary" onClick={() => navigator.clipboard?.writeText(newKey.key)}>Copy</button> <button className="link" onClick={() => setNewKey(null)}>I copied it, hide</button></div>
        </div>}
        {partners.length > 0 ? <table className="adm-table"><thead><tr><th>Name</th><th>Id</th><th>Status</th><th>Created</th><th>Expires</th><th>Categories</th><th /></tr></thead><tbody>
          {partners.map((p) => <tr key={p.id}><td><strong>{p.name}</strong></td><td><code>{p.id}</code></td><td><span className={`pill ${p.status === "active" ? "ok" : "warn"}`}>{p.status}</span></td><td>{p.created.slice(0, 10)}</td><td>{p.expires ? p.expires.slice(0, 10) : "never"}</td><td>{p.categories?.length ? p.categories.join(", ") : "all"}</td>
            <td>{p.status === "active" && <button className="link" disabled={busy} onClick={() => onRevoke(p)}>Revoke</button>}</td></tr>)}
        </tbody></table> : <p className="muted small">No API users yet.</p>}
      </section>}
    </section>
  );
}
