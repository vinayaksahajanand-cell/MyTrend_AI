import { useCallback, useEffect, useState } from "react";
import { posterUrl, videoUrl } from "./DevMedia.tsx";

// DEVELOPMENT ONLY (route #/admin, rendered under `import.meta.env.DEV`; backend = Vite dev plugin devadmin.ts).
// Uploading, validating or rights-reviewing a candidate NEVER activates it, never makes it selectable in the gallery, and never changes the catalogue.
interface Upload { original_name: string; size_bytes: number; sha256: string; uploaded_at: string; spaces?: { bucket: string; stored_at: string } | null; spaces_error?: string | null }
interface Validation { status: string; technical: string; faces: string; reasons: string[]; sha256: string; ran_at: string }
interface Rights { status: string; reviewer: string | null; reviewed_on: string | null; basis: string | null; evidence_ref: string | null; sha256: string | null }
interface Row { custom?: boolean; local_gallery?: boolean; poster?: boolean; id: string; title: string; category: string; faces: 1 | 2; admin_status: string; controls_enabled: boolean; release: { status: string; active: boolean }; upload: Upload | null; validation: Validation | null; rights: Rights }
interface State { spaces?: { configured: boolean; bucket: string | null }; max_upload_bytes: number; solo_enabled: number; duo_enabled: number; candidates: Row[]; deleted?: { id: string; title: string }[] }

const mb = (n: number) => `${(n / 1048576).toFixed(1)} MB`;
const RIGHTS_LABEL: Record<string, string> = { needs_review: "Needs review", rights_cleared: "Rights cleared", rejected: "Rejected" };

/** What still blocks a template from production. Empty = ready: an uploaded video that passed the technical check and the face check, and whose rights are cleared. */
function blockers(c: Row): string[] {
  const out: string[] = [];
  if (!c.upload) return ["no video uploaded"];
  if (!c.validation) out.push("not validated yet");
  else { if (c.validation.technical !== "pass") out.push("technical check failed"); if (c.validation.faces !== "pass") out.push("face check failed"); }
  if (c.rights.status !== "rights_cleared") out.push("rights not cleared");
  return out;
}
const previewSrc = (c: Row) => videoUrl(c.id, { v: c.upload!.sha256.slice(0, 12) });

export function AdminTemplates() {
  const [st, setSt] = useState<State | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  useEffect(() => { if (!preview) return; const k = (e: KeyboardEvent) => { if (e.key === "Escape") setPreview(null); }; window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k); }, [preview]);
  const load = useCallback(async () => {
    try { const r = await fetch("/__dev/admin/state"); const b = await r.json(); if (!r.ok) throw new Error(b?.error || `HTTP ${r.status}`); setSt(b); setErr(null); }
    catch (e: any) { setErr(String(e?.message || e)); }
  }, []);
  useEffect(() => { load(); }, [load]);

  async function call(id: string, label: string, req: () => Promise<Response>) {
    setBusy(id); setMsg(null);
    try { const r = await req(); const b = await r.json().catch(() => ({})); setMsg(r.ok ? `${label}: done (${id}).` : `${label} failed (${id}): ${b?.error || r.status}`); }
    catch (e: any) { setMsg(`${label} failed (${id}): ${String(e?.message || e)}`); }
    setBusy(null); await load();
  }
  const upload = (id: string, f: File) => call(id, "Upload", () => fetch(`/__dev/admin/upload/${encodeURIComponent(id)}?filename=${encodeURIComponent(f.name)}`, { method: "PUT", body: f }));
  const validate = (id: string) => call(id, "Validation", () => fetch(`/__dev/admin/validate/${encodeURIComponent(id)}`, { method: "POST" }));
  const remove = (id: string, title: string) => { if (window.confirm(`Delete "${title}" from the dev lists?\n\nThis only hides it here and in the gallery's candidate list (it can be restored below). catalogue.json and any uploaded file are not touched.`)) void call(id, "Delete", () => fetch(`/__dev/admin/delete/${encodeURIComponent(id)}`, { method: "POST" })); };
  const rename = (id: string, current: string) => { const v = window.prompt("New name for this template (display name only; leave empty to restore the original name):", current); if (v !== null) void call(id, "Rename", () => fetch(`/__dev/admin/rename/${encodeURIComponent(id)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: v }) })); };
  const publish = (id: string) => call(id, "Store in Spaces", () => fetch(`/__dev/admin/publish/${encodeURIComponent(id)}`, { method: "POST" }));
  const [form, setForm] = useState({ title: "", description: "", faces: 1 as 1 | 2, slot_left: "Person on the left", slot_right: "Person on the right" });
  const [file, setFile] = useState<File | null>(null);
  const NEW_CAT = "__new__";
  const slugCat = (v: string) => v.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40);
  const [cat, setCat] = useState("custom");
  const [newCat, setNewCat] = useState("");
  async function addTemplate(e: React.FormEvent) {
    e.preventDefault(); if (!file) return;
    setBusy("new"); setMsg(null);
    try {
      const r = await fetch("/__dev/admin/create", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...form, category: cat === NEW_CAT ? slugCat(newCat) : cat }) });
      const b = await r.json().catch(() => ({})); if (!r.ok) throw new Error(b?.error || `HTTP ${r.status}`);
      const u = await fetch(`/__dev/admin/upload/${encodeURIComponent(b.id)}?filename=${encodeURIComponent(file.name)}`, { method: "PUT", body: file });
      const ub = await u.json().catch(() => ({}));
      setMsg(u.ok ? `Template "${b.title}" added (${b.id}). Open the gallery to select it.${ub?.upload?.spaces_error ? ` Spaces: ${ub.upload.spaces_error}` : ""}` : `Template created (${b.id}) but the video upload failed: ${ub?.error || u.status}. Use "Upload MP4" on its row.`);
      if (u.ok) { setForm({ ...form, title: "", description: "" }); setFile(null); setNewCat(""); }
    } catch (x: any) { setMsg(`Add template failed: ${String(x?.message || x)}`); }
    setBusy(null); await load();
  }
  const restore = (id: string) => call(id, "Restore", () => fetch(`/__dev/admin/restore/${encodeURIComponent(id)}`, { method: "POST" }));

  if (err) return <section className="adm"><h1>Template admin (development only)</h1><p className="error" role="status">Not available: {err}</p></section>;
  if (!st) return <section className="adm"><h1>Template admin (development only)</h1><p className="muted">Loading...</p></section>;
  return (
    <section className="adm" data-testid="admin">
      <h1>Template admin <span className="pill dev">development only</span></h1>
      <p className="muted small">Upload an <strong>MP4</strong> (9:16, up to {Math.round(st.max_upload_bytes / 1048576)} MB) against a candidate: a poster image is made and the template then shows up in your <strong>localhost gallery</strong> with a play button (start the local API on <code>out/dev_admin/local_api/</code>, see docs). Jobs on it are simulated. Delete only hides a candidate from the dev lists (restore below); <code>catalogue.json</code> is never changed and nothing reaches production. Rights review is switched off for now.</p>
      <form className="adm-new" onSubmit={addTemplate} data-testid="admin-add" style={{ display: "grid", gap: 8, maxWidth: 520, margin: "12px 0", padding: 12, border: "1px solid #8884", borderRadius: 8 }}>
        <strong>Add a new template</strong>
        <label>Name <input required maxLength={80} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} data-add="title" /></label>
        <label>Description (optional) <input maxLength={280} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} data-add="description" /></label>
        <label>People in the video <select value={form.faces} onChange={(e) => setForm({ ...form, faces: Number(e.target.value) as 1 | 2 })} data-add="faces"><option value={1}>1 person (solo)</option><option value={2}>2 people (duo)</option></select></label>
        {form.faces === 2 && <div style={{ display: "flex", gap: 8 }}><label>Photo 1 is <input maxLength={40} value={form.slot_left} onChange={(e) => setForm({ ...form, slot_left: e.target.value })} /></label><label>Photo 2 is <input maxLength={40} value={form.slot_right} onChange={(e) => setForm({ ...form, slot_right: e.target.value })} /></label></div>}
        <label>Category <select value={cat} onChange={(e) => setCat(e.target.value)} data-add="category">{Array.from(new Set(["custom", ...st.candidates.map((c) => c.category)])).map((c) => <option key={c} value={c}>{c}</option>)}<option value={NEW_CAT}>+ New category...</option></select></label>
        {cat === NEW_CAT && <label>New category name <input required maxLength={40} value={newCat} onChange={(e) => setNewCat(e.target.value)} data-add="new-category" placeholder="e.g. festival wishes" /> <span className="muted small">id: <code>{slugCat(newCat) || "..."}</code></span></label>}
        <label>Video (MP4, 9:16) <input required type="file" accept=".mp4,video/mp4" onChange={(e) => setFile(e.target.files?.[0] ?? null)} data-add="file" /></label>
        <button type="submit" disabled={busy === "new" || !file || !form.title.trim() || (cat === NEW_CAT && !slugCat(newCat))} data-add="submit">{busy === "new" ? "Adding..." : "Add template"}</button>
        <span className="muted small">{st.spaces?.configured ? <>The video and its poster are also stored in your DigitalOcean Space <code>{st.spaces.bucket}</code>.</> : <>DigitalOcean Spaces is not configured: files stay on this PC (set <code>S3_ENDPOINT</code>, <code>S3_BUCKET</code>, <code>S3_ACCESS_KEY_ID</code>, <code>S3_SECRET_ACCESS_KEY</code> in <code>.env</code> and restart).</>}</span>
      </form>
      {msg && <p role="status" data-testid="admin-msg"><strong>{msg}</strong></p>}
      <p className="muted small">{st.candidates.length} candidates: {st.solo_enabled} solo and {st.duo_enabled} duo, all with controls (duo files are checked for exactly 2 faces).</p>
      <table>
        <thead><tr><th>Candidate</th><th>Type</th><th>Upload</th><th>Technical</th><th>Faces</th><th>Rights review</th><th>Production</th><th>Actions</th></tr></thead>
        <tbody>
          {st.candidates.map((c) => (
            <tr key={c.id} data-id={c.id}>
              <td><strong>{c.title}</strong>{c.custom && <> <span className="pill ok">Custom</span></>}<br /><code>{c.id}</code><br /><span className="muted">{c.category}</span><br />{c.local_gallery ? <span className="pill ok" data-local-gallery={c.id} title="Has an uploaded video: it shows and opens in your localhost gallery">Live in local gallery</span> : <span className="pill warn" title="No video uploaded yet (production switch in catalogue.json is off)">{c.release.active ? "Active" : "Inactive: upload an MP4"}</span>}</td>
              <td>{c.faces === 2 ? "Duo (2 people)" : "Solo"}</td>
              <td data-col="upload">{c.upload ? <>{c.poster && <img className="admposter" src={posterUrl(c.id, { v: c.upload.sha256.slice(0, 12) })} alt={`Poster of ${c.upload.original_name}`} />}{c.upload.original_name}<br />{mb(c.upload.size_bytes)}<br />{c.upload.spaces ? <span className="pill ok" data-spaces={c.id}>In Spaces</span> : c.upload.spaces_error ? <span className="pill warn" title={c.upload.spaces_error}>Spaces failed</span> : st.spaces?.configured ? <span className="pill warn">Not in Spaces yet</span> : null}<br /><span className="sha">{c.upload.sha256}</span></> : <span className="muted">No file</span>}</td>
              <td data-col="technical">{c.validation ? <span className={`pill ${c.validation.technical === "pass" ? "ok" : "warn"}`}>{c.validation.technical}</span> : <span className="muted">not run</span>}</td>
              <td data-col="faces">{c.validation ? <span className={`pill ${c.validation.faces === "pass" ? "ok" : "warn"}`}>{c.validation.faces}</span> : <span className="muted">not run</span>}
                {c.validation && c.validation.reasons.length > 0 && <ul className="reasons">{c.validation.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>}</td>
              <td data-col="rights"><span className={`pill ${c.rights.status === "rights_cleared" ? "ok" : "warn"}`}>{RIGHTS_LABEL[c.rights.status] ?? c.rights.status}</span>
                {c.rights.reviewer && <><br /><span className="small muted">{c.rights.reviewer}, {c.rights.reviewed_on}</span></>}</td>
              <td data-col="production">{(() => { const b = blockers(c); return b.length === 0
                ? <><span className="pill ok" data-ready={c.id}>Ready for production</span><br /><button className="primary" onClick={() => setPreview(c.id)} data-preview={c.id} title="Play the uploaded video as it will be used">Preview</button></>
                : <span className="pill warn" data-notready={c.id} title={b.join(", ")}>Not ready</span>; })()}
                {blockers(c).length > 0 && <ul className="reasons">{blockers(c).map((r) => <li key={r}>{r}</li>)}</ul>}</td>
              <td>{c.controls_enabled ? (
                <div className="actions">
                  <label className="btn">{c.upload ? "Replace MP4" : "Upload MP4"}<input type="file" accept=".mp4,video/mp4" hidden disabled={busy === c.id} data-upload={c.id} onChange={(e) => { const f = e.target.files?.[0]; if (f) upload(c.id, f); e.target.value = ""; }} /></label>
                  <button disabled={!c.upload || busy === c.id} onClick={() => validate(c.id)} data-validate={c.id}>Validate</button>
                  {st.spaces?.configured && <button disabled={!c.upload || busy === c.id} onClick={() => publish(c.id)} data-publish={c.id} title="Store this video and its poster in DigitalOcean Spaces">Store in Spaces</button>}
                  <button disabled={busy === c.id} onClick={() => rename(c.id, c.title)} data-rename={c.id}>Rename</button>
                  <button disabled={busy === c.id} onClick={() => remove(c.id, c.title)} data-delete={c.id}>Delete</button>
                </div>) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {preview && (() => { const c = st.candidates.find((x) => x.id === preview); if (!c || !c.upload) return null; return (
        <div className="admpreview" role="dialog" aria-modal="true" aria-label={`Preview of ${c.title}`} data-testid="admin-preview" onClick={() => setPreview(null)}>
          <div className="admpreview-box" onClick={(e) => e.stopPropagation()}>
            <div className="admpreview-head"><strong>{c.title}</strong> <span className="pill ok">Ready for production</span><button onClick={() => setPreview(null)} data-preview-close>Close</button></div>
            <video className="admpreview-video" src={previewSrc(c)} poster={c.poster ? posterUrl(c.id, { v: c.upload.sha256.slice(0, 12) }) : undefined} controls autoPlay loop playsInline data-testid="admin-preview-video" />
            <p className="muted small">{c.upload.original_name}, {mb(c.upload.size_bytes)}, {c.faces === 2 ? "two people" : "one person"}. Esc or a click outside closes this.</p>
          </div>
        </div>); })()}
      {st.deleted && st.deleted.length > 0 && (
        <p className="muted small" data-testid="admin-deleted">Deleted from the dev lists ({st.deleted.length}): {st.deleted.map((d) => (
          <span key={d.id}>{d.title} (<code>{d.id}</code>) <button className="link" disabled={busy === d.id} onClick={() => restore(d.id)} data-restore={d.id}>Restore</button>{" "}</span>))}</p>
      )}
    </section>
  );
}
