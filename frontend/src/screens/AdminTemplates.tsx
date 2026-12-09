import { useCallback, useEffect, useState } from "react";
import { posterUrl } from "./DevMedia.tsx";

// DEVELOPMENT ONLY (route #/admin, rendered under `import.meta.env.DEV`; backend = Vite dev plugin devadmin.ts).
// Uploading, validating or rights-reviewing a candidate NEVER activates it, never makes it selectable in the gallery, and never changes the catalogue.
interface Upload { original_name: string; size_bytes: number; sha256: string; uploaded_at: string }
interface Validation { status: string; technical: string; faces: string; reasons: string[]; sha256: string; ran_at: string }
interface Rights { status: string; reviewer: string | null; reviewed_on: string | null; basis: string | null; evidence_ref: string | null; sha256: string | null }
interface Row { local_gallery?: boolean; poster?: boolean; id: string; title: string; category: string; faces: 1 | 2; admin_status: string; controls_enabled: boolean; release: { status: string; active: boolean }; upload: Upload | null; validation: Validation | null; rights: Rights }
interface State { max_upload_bytes: number; solo_enabled: number; duo_enabled: number; candidates: Row[]; deleted?: { id: string; title: string }[] }

const mb = (n: number) => `${(n / 1048576).toFixed(1)} MB`;
const RIGHTS_LABEL: Record<string, string> = { needs_review: "Needs review", rights_cleared: "Rights cleared", rejected: "Rejected" };

export function AdminTemplates() {
  const [st, setSt] = useState<State | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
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
  const NEW = "__new__";
  const slug = (v: string) => v.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40);
  const [nt, setNt] = useState({ title: "", description: "", faces: "1", category: "custom" });
  const [newCat, setNewCat] = useState("");
  const [ntFile, setNtFile] = useState<File | null>(null);
  /** Add a NEW template: create the record, upload its MP4 and run the validation in one step; the local API pair and the committed seed update themselves. */
  async function createTemplate(e: React.FormEvent) {
    e.preventDefault(); setBusy("new"); setMsg(null);
    try {
      const r = await fetch("/__dev/admin/create", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: nt.title, description: nt.description, faces: Number(nt.faces), category: nt.category === NEW ? slug(newCat) : nt.category }) });
      const b = await r.json().catch(() => ({})); if (!r.ok) throw new Error(b?.error || `HTTP ${r.status}`);
      if (ntFile) {
        const u = await fetch(`/__dev/admin/upload/${encodeURIComponent(b.id)}?filename=${encodeURIComponent(ntFile.name)}`, { method: "PUT", body: ntFile }); const ub = await u.json().catch(() => ({}));
        if (!u.ok) throw new Error(`created ${b.id}, but the upload failed: ${ub?.error || u.status}`);
        const v = await fetch(`/__dev/admin/validate/${encodeURIComponent(b.id)}`, { method: "POST" }); const vb = await v.json().catch(() => ({}));
        setMsg(`Created ${b.id}: uploaded, validation ${vb?.validation?.status ?? (v.ok ? "done" : "failed")}. It is now in the local API registry/catalog and the committed seed (deploy/templates_seed).`);
      } else setMsg(`Created ${b.id}. Upload its MP4 below: nothing is listed in the API until a video exists.`);
      setNt({ title: "", description: "", faces: "1", category: "custom" }); setNewCat(""); setNtFile(null);
    } catch (er: any) { setMsg(`Create failed: ${String(er?.message || er)}`); }
    setBusy(null); await load();
  }
  const upload = (id: string, f: File) => call(id, "Upload", () => fetch(`/__dev/admin/upload/${encodeURIComponent(id)}?filename=${encodeURIComponent(f.name)}`, { method: "PUT", body: f }));
  const validate = (id: string) => call(id, "Validation", () => fetch(`/__dev/admin/validate/${encodeURIComponent(id)}`, { method: "POST" }));
  const remove = (id: string, title: string) => { if (window.confirm(`Delete "${title}" from the dev lists?\n\nThis only hides it here and in the gallery's candidate list (it can be restored below). catalogue.json and any uploaded file are not touched.`)) void call(id, "Delete", () => fetch(`/__dev/admin/delete/${encodeURIComponent(id)}`, { method: "POST" })); };
  const rename = (id: string, current: string) => { const v = window.prompt("New name for this template (display name only; leave empty to restore the original name):", current); if (v !== null) void call(id, "Rename", () => fetch(`/__dev/admin/rename/${encodeURIComponent(id)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: v }) })); };
  const restore = (id: string) => call(id, "Restore", () => fetch(`/__dev/admin/restore/${encodeURIComponent(id)}`, { method: "POST" }));

  if (err) return <section className="adm"><h1>Template admin (development only)</h1><p className="error" role="status">Not available: {err}</p></section>;
  if (!st) return <section className="adm"><h1>Template admin (development only)</h1><p className="muted">Loading...</p></section>;
  return (
    <section className="adm" data-testid="admin">
      <h1>Template admin <span className="pill dev">development only</span></h1>
      <p className="muted small">Upload an <strong>MP4</strong> (9:16, up to {Math.round(st.max_upload_bytes / 1048576)} MB) against a candidate: a poster image is made and the template then shows up in your <strong>localhost gallery</strong> with a play button (start the local API on <code>out/dev_admin/local_api/</code>, see docs). Jobs on it are simulated. Delete only hides a candidate from the dev lists (restore below); <code>catalogue.json</code> is never changed and nothing reaches production. Rights review is switched off for now.</p>
      <form onSubmit={createTemplate} data-testid="admin-create" className="admcreate">
        <h2>Add a template</h2>
        <label>Title <input required maxLength={80} value={nt.title} onChange={(e) => setNt({ ...nt, title: e.target.value })} data-create="title" /></label>{" "}
        <label>People <select value={nt.faces} onChange={(e) => setNt({ ...nt, faces: e.target.value })} data-create="faces"><option value="1">1 (solo)</option><option value="2">2 (duo)</option></select></label>{" "}
        <label>Category <select value={nt.category} onChange={(e) => setNt({ ...nt, category: e.target.value })} data-create="category">{["custom", ...Array.from(new Set(st.candidates.map((c) => c.category)))].filter((v, i, a) => a.indexOf(v) === i).map((c) => <option key={c} value={c}>{c}</option>)}<option value={NEW}>+ New category...</option></select></label>{" "}
        {nt.category === NEW && <><label>New category name <input required maxLength={40} value={newCat} onChange={(e) => setNewCat(e.target.value)} data-create="new-category" placeholder="e.g. festival wishes" /></label> <span className="muted small">id: <code>{slug(newCat) || "..."}</code></span>{" "}</>}
        <label>Description <input maxLength={300} value={nt.description} onChange={(e) => setNt({ ...nt, description: e.target.value })} data-create="description" /></label>{" "}
        <label>MP4 (optional now) <input type="file" accept=".mp4,video/mp4" onChange={(e) => setNtFile(e.target.files?.[0] ?? null)} data-create="file" /></label>{" "}
        <button type="submit" disabled={busy === "new" || !nt.title.trim() || (nt.category === NEW && !slug(newCat))} data-create="submit">{busy === "new" ? "Creating..." : "Create template"}</button>
        <p className="muted small">The id is made from the title. After the video is uploaded the template is written automatically to the local API registry and catalogue and to the committed seed, so it is ready for API testing.</p>
      </form>
      {msg && <p role="status" data-testid="admin-msg"><strong>{msg}</strong></p>}
      <p className="muted small">{st.candidates.length} candidates: {st.solo_enabled} solo and {st.duo_enabled} duo, all with controls (duo files are checked for exactly 2 faces).</p>
      <table>
        <thead><tr><th>Candidate</th><th>Type</th><th>Upload</th><th>Technical</th><th>Faces</th><th>Rights review</th><th>Actions</th></tr></thead>
        <tbody>
          {st.candidates.map((c) => (
            <tr key={c.id} data-id={c.id}>
              <td><strong>{c.title}</strong><br /><code>{c.id}</code><br /><span className="muted">{c.category}</span><br />{c.local_gallery ? <span className="pill ok" data-local-gallery={c.id} title="Has an uploaded video: it shows and opens in your localhost gallery">Live in local gallery</span> : <span className="pill warn" title="No video uploaded yet (production switch in catalogue.json is off)">{c.release.active ? "Active" : "Inactive: upload an MP4"}</span>}</td>
              <td>{c.faces === 2 ? "Duo (2 people)" : "Solo"}</td>
              <td data-col="upload">{c.upload ? <>{c.poster && <img className="admposter" src={posterUrl(c.id, { v: c.upload.sha256.slice(0, 12) })} alt={`Poster of ${c.upload.original_name}`} />}{c.upload.original_name}<br />{mb(c.upload.size_bytes)}<br /><span className="sha">{c.upload.sha256}</span></> : <span className="muted">No file</span>}</td>
              <td data-col="technical">{c.validation ? <span className={`pill ${c.validation.technical === "pass" ? "ok" : "warn"}`}>{c.validation.technical}</span> : <span className="muted">not run</span>}</td>
              <td data-col="faces">{c.validation ? <span className={`pill ${c.validation.faces === "pass" ? "ok" : "warn"}`}>{c.validation.faces}</span> : <span className="muted">not run</span>}
                {c.validation && c.validation.reasons.length > 0 && <ul className="reasons">{c.validation.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>}</td>
              <td data-col="rights"><span className={`pill ${c.rights.status === "rights_cleared" ? "ok" : "warn"}`}>{RIGHTS_LABEL[c.rights.status] ?? c.rights.status}</span>
                {c.rights.reviewer && <><br /><span className="small muted">{c.rights.reviewer}, {c.rights.reviewed_on}</span></>}</td>
              <td>{c.controls_enabled ? (
                <div className="actions">
                  <label className="btn">{c.upload ? "Replace MP4" : "Upload MP4"}<input type="file" accept=".mp4,video/mp4" hidden disabled={busy === c.id} data-upload={c.id} onChange={(e) => { const f = e.target.files?.[0]; if (f) upload(c.id, f); e.target.value = ""; }} /></label>
                  <button disabled={!c.upload || busy === c.id} onClick={() => validate(c.id)} data-validate={c.id}>Validate</button>
                  <button disabled={busy === c.id} onClick={() => rename(c.id, c.title)} data-rename={c.id}>Rename</button>
                  <button disabled={busy === c.id} onClick={() => remove(c.id, c.title)} data-delete={c.id}>Delete</button>
                </div>) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {st.deleted && st.deleted.length > 0 && (
        <p className="muted small" data-testid="admin-deleted">Deleted from the dev lists ({st.deleted.length}): {st.deleted.map((d) => (
          <span key={d.id}>{d.title} (<code>{d.id}</code>) <button className="link" disabled={busy === d.id} onClick={() => restore(d.id)} data-restore={d.id}>Restore</button>{" "}</span>))}</p>
      )}
    </section>
  );
}
