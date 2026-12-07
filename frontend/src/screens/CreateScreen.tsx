import { useEffect, useMemo, useRef, useState } from "react";
import type { Template, UploadProgress } from "../api/mytrend_client.ts";
import { api, explain, MytrendApiError } from "../api.ts";
import { go } from "../App.tsx";
import { consentFields, emptyState, incompleteSlots, missingMessage, wordingFrom, type DeclarationState, type Field } from "../consent.ts";
import { DevPlayer, useDevMedia } from "./DevMedia.tsx";

const MAX_BYTES = 10 * 1024 * 1024;       // the API refuses photos over 10 MB each (docs/API_HANDOFF/openapi.yaml); check here first so the user is told before uploading

/** Photo(s) + the 18+ confirmation per person -> upload with progress -> job. One person or two, decided by the template's `faces`. */
export function CreateScreen({ templateId }: { templateId: string }) {
  const [template, setTemplate] = useState<Template | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  useEffect(() => { api.getTemplate(templateId).then(setTemplate, (e) => setLoadError(explain(e).message)); }, [templateId]);
  if (loadError) return <div className="card"><p role="alert" className="error">{loadError}</p><a href="#/">Back to templates</a></div>;
  if (!template) return <p className="muted">Loading...</p>;
  return <CreateForm template={template} />;
}

function CreateForm({ template }: { template: Template }) {
  const media = useDevMedia();
  const slots = api.slotsFor(template);
  const [photos, setPhotos] = useState<Record<Field, File | null>>({ photo: null, photo_2: null });
  const wording = useMemo(() => wordingFrom(import.meta.env), []);
  const [decl, setDecl] = useState<DeclarationState>(emptyState());
  const [declError, setDeclError] = useState<string | null>(null);
  const [fileErrors, setFileErrors] = useState<Record<Field, string | null>>({ photo: null, photo_2: null });
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [checking, setChecking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ message: string; requestId: string | null; action: string } | null>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);

  const previews = useMemo(() => ({ photo: photos.photo && URL.createObjectURL(photos.photo), photo_2: photos.photo_2 && URL.createObjectURL(photos.photo_2) }), [photos]);
  useEffect(() => () => { for (const u of Object.values(previews)) if (u) URL.revokeObjectURL(u); }, [previews]);

  const ready = slots.every((s) => photos[s.field]) && !busy;       // photos first; a missing declaration is explained on click, not hidden behind a dead button
  if (!wording) return <div className="card"><p role="alert" className="error">Creating videos is not available yet: the consent statements for this app are not configured.</p><a href="#/">Back to templates</a></div>;

  function pick(field: Field, f: File | null) {
    let msg: string | null = null;
    if (f && !/^image\/(jpeg|png)$/.test(f.type)) { msg = "Use a JPEG or PNG photo (take a new photo with the camera)."; f = null; }
    else if (f && f.size > MAX_BYTES) { msg = "This photo is too large. Take a new one or choose a smaller file."; f = null; }
    setFileErrors((e) => ({ ...e, [field]: msg })); setPhotos((p) => ({ ...p, [field]: f })); setError(null); setDeclError(null);
  }
  // the browser could not decode the chosen file (damaged, or not really a JPEG/PNG): refuse it now instead of uploading it
  const undecodable = (field: Field) => { setFileErrors((e) => ({ ...e, [field]: "This photo can't be opened. Take a new photo or choose another file." })); setPhotos((p) => ({ ...p, [field]: null })); setDecl((a) => ({ ...a, [field]: { age: false, rights: false } })); };
  const swap = () => { setPhotos((p) => ({ photo: p.photo_2, photo_2: p.photo })); setDecl(emptyState()); };   // the ticks belong to the person: ask again after a swap

  async function submit() {
    const missing = missingMessage(slots, decl);                        // every person needs BOTH statements: nothing is sent, nothing assumed
    if (missing) { setDeclError(missing); return; }
    setDeclError(null); setError(null); setProgress(null); setChecking(false); setBusy(true);
    abort.current = new AbortController();
    try {
      const { job } = await api.createJob({
        templateId: template.id, photo: photos.photo!, ...consentFields(template.faces, decl),
        ...(template.faces === 2 ? { photo2: photos.photo_2! } : {}),
        signal: abort.current.signal,
        onUploadProgress: (p) => { setProgress(p); if (p.fraction >= 1) setChecking(true); },
      });
      go(`/job/${job.job_id}`);
    } catch (e) {
      if (e instanceof MytrendApiError && e.code === "CANCELLED") return;
      const d = explain(e);
      setError(d);
      if (d.action === "retake_photo") { setPhotos({ photo: null, photo_2: null }); setDecl(emptyState()); }     // the API said a photo is the problem: ask for new ones
      if (d.action === "wait" && e instanceof MytrendApiError && e.code === "TOO_MANY_JOBS") setError({ ...d, message: `${d.message} You can follow your other video in My videos.` });
    } finally { setBusy(false); setChecking(false); setProgress(null); }
  }

  return (
    <section>
      <p><a href="#/">← All templates</a></p>
      <h1>{template.title}</h1>
      <p className="muted">{template.faces === 2 ? "Two people" : "One person"} · {template.duration_s} s video. {template.description}</p>
      {import.meta.env.DEV && media[template.id]?.video && <DevPlayer id={template.id} m={media[template.id]} />}
      <div className={`slots n${slots.length}`}>
        {slots.map((s) => (
          <div className="card slot" key={s.field}>
            <h2>{s.label}</h2>
            <div className="shot">{previews[s.field] ? <img src={previews[s.field]!} alt={`Preview: ${s.label}`} onError={() => undecodable(s.field)} /> : <span className="muted">No photo yet</span>}</div>
            <label className="btn">
              {photos[s.field] ? "Retake / change photo" : "Take or choose a photo"}
              {/* capture="user" opens the front camera on phones; on a computer it opens the file picker. */}
              <input type="file" accept="image/jpeg,image/png" capture="user" hidden onChange={(e) => { pick(s.field, e.target.files?.[0] ?? null); e.target.value = ""; }} />
            </label>
            {fileErrors[s.field] && <p role="alert" className="error">{fileErrors[s.field]}</p>}
            {/* two statements per person; the text is configuration (src/consent.ts), never hard-coded legal wording. ONE <span> per label: the label is a flex row */}
            {(["age", "rights"] as const).map((k) => (
              <label className="check" key={k}>
                <input type="checkbox" checked={decl[s.field][k]} disabled={!photos[s.field]} aria-label={`${s.label}: ${wording[k]}`}
                       onChange={(e) => { setDecl((d) => ({ ...d, [s.field]: { ...d[s.field], [k]: e.target.checked } })); setDeclError(null); }} />
                <span>{wording[k]}</span>
              </label>
            ))}
            {declError && incompleteSlots([s.field], decl).length > 0 && <p role="alert" className="error small">Both statements are needed{slots.length > 1 ? ` for “${s.label}”` : ""}.</p>}
          </div>
        ))}
      </div>
      {template.faces === 2 && <p><button className="link" onClick={swap} disabled={busy}>⇄ Swap the two photos</button></p>}
      <button className="primary big" disabled={!ready} onClick={submit}>{busy ? "Working..." : "Create my video"}</button>
      {declError && <p role="alert" className="error box">{declError}</p>}
      {busy && !checking && progress && <progress value={progress.fraction} max={1} aria-label="Upload progress" />}
      {checking && <p className="muted" aria-live="polite">Checking your photo{slots.length > 1 ? "s" : ""}...</p>}
      {error && (
        <div role="alert" className="error box">
          <p>{error.message}{error.requestId ? <span className="muted small"> (reference {error.requestId})</span> : null}</p>
          {error.action === "retake_photo" && <p className="small">Please take a new photo and try again.</p>}
        </div>
      )}
    </section>
  );
}
