import { useEffect, useMemo, useRef, useState } from "react";
import type { Template, UploadProgress } from "../api/mytrend_client.ts";
import { api, explain, MytrendApiError } from "../api.ts";
import { go } from "../App.tsx";

type Field = "photo" | "photo_2";
const MAX_BYTES = 12 * 1024 * 1024;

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
  const slots = api.slotsFor(template);
  const [photos, setPhotos] = useState<Record<Field, File | null>>({ photo: null, photo_2: null });
  const [ages, setAges] = useState<Record<Field, boolean>>({ photo: false, photo_2: false });
  const [fileErrors, setFileErrors] = useState<Record<Field, string | null>>({ photo: null, photo_2: null });
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [checking, setChecking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ message: string; requestId: string | null; action: string } | null>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);

  const previews = useMemo(() => ({ photo: photos.photo && URL.createObjectURL(photos.photo), photo_2: photos.photo_2 && URL.createObjectURL(photos.photo_2) }), [photos]);
  useEffect(() => () => { for (const u of Object.values(previews)) if (u) URL.revokeObjectURL(u); }, [previews]);

  const ready = slots.every((s) => photos[s.field] && ages[s.field]) && !busy;

  function pick(field: Field, f: File | null) {
    let msg: string | null = null;
    if (f && !/^image\/(jpeg|png)$/.test(f.type)) { msg = "Use a JPEG or PNG photo (take a new photo with the camera)."; f = null; }
    else if (f && f.size > MAX_BYTES) { msg = "This photo is too large. Take a new one or choose a smaller file."; f = null; }
    setFileErrors((e) => ({ ...e, [field]: msg })); setPhotos((p) => ({ ...p, [field]: f })); setError(null);
  }
  const swap = () => { setPhotos((p) => ({ photo: p.photo_2, photo_2: p.photo })); setAges({ photo: false, photo_2: false }); };   // the ticks belong to the person: ask again after a swap

  async function submit() {
    setError(null); setProgress(null); setChecking(false); setBusy(true);
    abort.current = new AbortController();
    try {
      const { job } = await api.createJob({
        templateId: template.id, photo: photos.photo!, ageConfirmed: ages.photo,
        ...(template.faces === 2 ? { photo2: photos.photo_2!, ageConfirmed2: ages.photo_2 } : {}),
        signal: abort.current.signal,
        onUploadProgress: (p) => { setProgress(p); if (p.fraction >= 1) setChecking(true); },
      });
      go(`/job/${job.job_id}`);
    } catch (e) {
      if (e instanceof MytrendApiError && e.code === "CANCELLED") return;
      const d = explain(e);
      setError(d);
      if (d.action === "retake_photo") { setPhotos({ photo: null, photo_2: null }); setAges({ photo: false, photo_2: false }); }     // the API said a photo is the problem: ask for new ones
      if (d.action === "wait" && e instanceof MytrendApiError && e.code === "TOO_MANY_JOBS") setError({ ...d, message: `${d.message} You can follow your other video in My videos.` });
    } finally { setBusy(false); setChecking(false); setProgress(null); }
  }

  return (
    <section>
      <p><a href="#/">← All templates</a></p>
      <h1>{template.title}</h1>
      <p className="muted">{template.faces === 2 ? "Two people" : "One person"} · {template.duration_s} s video. {template.description}</p>
      <div className={`slots n${slots.length}`}>
        {slots.map((s) => (
          <div className="card slot" key={s.field}>
            <h2>{s.label}</h2>
            <div className="shot">{previews[s.field] ? <img src={previews[s.field]!} alt={`Preview: ${s.label}`} /> : <span className="muted">No photo yet</span>}</div>
            <label className="btn">
              {photos[s.field] ? "Retake / change photo" : "Take or choose a photo"}
              {/* capture="user" opens the front camera on phones; on a computer it opens the file picker. */}
              <input type="file" accept="image/jpeg,image/png" capture="user" hidden onChange={(e) => { pick(s.field, e.target.files?.[0] ?? null); e.target.value = ""; }} />
            </label>
            {fileErrors[s.field] && <p role="alert" className="error">{fileErrors[s.field]}</p>}
            <label className="check">
              <input type="checkbox" checked={ages[s.field]} disabled={!photos[s.field]} onChange={(e) => setAges((a) => ({ ...a, [s.field]: e.target.checked }))} />
              {template.faces === 2 ? <> I confirm that <b>{s.label.toLowerCase()}</b> is 18 or older, this photo shows them, and they agree to be used in this video.</> : <> I am 18 or older, this photo shows me, and I agree to be used in this video.</>}
            </label>
          </div>
        ))}
      </div>
      {template.faces === 2 && <p><button className="link" onClick={swap} disabled={busy}>⇄ Swap the two photos</button></p>}
      <button className="primary big" disabled={!ready} onClick={submit}>{busy ? "Working..." : "Create my video"}</button>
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
