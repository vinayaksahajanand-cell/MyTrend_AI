// A compact React example of the whole app flow on top of mytrend_client.ts: templates -> photo slots (one person or two) with the 18+ ticks -> upload progress -> polling -> video preview and
// download -> history. It shows the PATTERNS (state, cleanup, error handling); style it and replace the file inputs with your camera screen.
// STATUS: type-checked (`npm run typecheck:examples` in web/), not rendered in a browser: the same client calls are exercised in a real browser by examples/browser/index.html.
import { useCallback, useEffect, useRef, useState } from "react";
import { MytrendApiError, describeError, type Job, type MytrendClient, type Template, type UploadProgress } from "../mytrend_client.ts";

/** Templates for the picker. */
export function useTemplates(api: MytrendClient) {
  const [templates, setTemplates] = useState<Template[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.listTemplates().then(setTemplates, (e) => setError(describeError(e).message)); }, [api]);
  return { templates, error };
}

/** Polls one job until it is completed or failed. Stops when the component unmounts, and refreshes at once when the tab becomes visible again. */
export function useJob(api: MytrendClient, jobId: string | null) {
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<MytrendApiError | null>(null);
  useEffect(() => {
    if (!jobId) return;
    const stop = new AbortController();
    setJob(null); setError(null);
    api.waitForJob(jobId, { signal: stop.signal, onUpdate: setJob }).catch((e: MytrendApiError) => { if (e.code !== "CANCELLED") setError(e); });
    return () => stop.abort();                                           // leaving the screen stops the polling
  }, [api, jobId]);
  return { job, error };
}

/** Two-person mapping: slot 0 is `photo` (person 1), slot 1 is `photo_2` (person 2). The labels come from the template, so the screen can say "Person on the left" / "Person on the right". */
export function CreateVideo({ api, template, onCreated }: { api: MytrendClient; template: Template; onCreated: (jobId: string) => void }) {
  const slots = api.slotsFor(template);                                   // [{field:"photo", label}, {field:"photo_2", label}] for a two-person template
  const [photos, setPhotos] = useState<Record<string, Blob | null>>({ photo: null, photo_2: null });
  const [ages, setAges] = useState<Record<string, boolean>>({ photo: false, photo_2: false });          // one 18+ tick PER PERSON
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<ReturnType<typeof describeError> | null>(null);
  const abort = useRef<AbortController | null>(null);

  const ready = slots.every((s) => photos[s.field] && ages[s.field]);
  const swap = () => setPhotos((p) => ({ photo: p.photo_2, photo_2: p.photo }));      // the user put the photos in the wrong slots

  const submit = useCallback(async () => {
    setError(null); setProgress(null); setChecking(false);
    abort.current = new AbortController();
    try {
      const { job } = await api.createJob({
        templateId: template.id, photo: photos.photo!, ageConfirmed: ages.photo,
        ...(template.faces === 2 ? { photo2: photos.photo_2!, ageConfirmed2: ages.photo_2 } : {}),
        signal: abort.current.signal,
        onUploadProgress: (p) => { setProgress(p); if (p.fraction >= 1) setChecking(true); },    // all bytes sent: now the server checks the photo(s)
      });
      onCreated(job.job_id);
    } catch (e) {
      const d = describeError(e);
      if ((e as MytrendApiError).code !== "CANCELLED") setError(d);
      if (d.action === "retake_photo") setPhotos({ photo: null, photo_2: null });          // the API said a photo is the problem: ask for a new one
    } finally { setChecking(false); }
  }, [api, template, photos, ages, onCreated]);

  return (
    <section>
      <h2>{template.title}</h2>
      {slots.map((s) => (
        <label key={s.field}>
          {s.label}
          {/* v1 is camera-only: `capture` opens the camera on phones. For a strict camera-only web flow use getUserMedia. */}
          <input type="file" accept="image/*" capture="user" onChange={(e) => setPhotos((p) => ({ ...p, [s.field]: e.target.files?.[0] ?? null }))} />
          <input type="checkbox" checked={ages[s.field]} onChange={(e) => setAges((a) => ({ ...a, [s.field]: e.target.checked }))} /> I am 18 or older and this photo shows me
        </label>
      ))}
      {template.faces === 2 && <button type="button" onClick={swap}>Swap the two photos</button>}
      <button type="button" disabled={!ready || (progress !== null && !error)} onClick={submit}>Create my video</button>
      {progress && <progress value={progress.fraction} max={1} />}
      {checking && <p>Checking your photo...</p>}
      {error && <p role="alert">{error.message}{error.action === "sign_in" ? " (sign in)" : ""}{error.requestId ? ` (reference ${error.requestId})` : ""}</p>}
    </section>
  );
}

/** Progress, then the video preview and a download button; failures show the API's own message and the right next step. */
export function JobView({ api, jobId }: { api: MytrendClient; jobId: string }) {
  const { job, error } = useJob(api, jobId);
  const [src, setSrc] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    if (job?.state !== "completed") return;
    api.getVideoLink(jobId).then((l) => setSrc(l.download_url), (e) => { if ((e as MytrendApiError).code === "VIDEO_UNAVAILABLE") setGone(true); });    // ask when needed; never store the link
  }, [api, jobId, job?.state]);
  if (error) return <p role="alert">{describeError(error).message}</p>;
  if (!job) return <p>Loading...</p>;
  if (job.state === "failed") return <p role="alert">{job.message}{job.category === "photo" ? " Try new photos." : " Please try again later."}</p>;
  if (job.state !== "completed") return <div><progress value={job.progress} max={100} /> {job.message}</div>;
  if (gone) return <p>This video is no longer available.</p>;
  return src ? <div><video src={src} controls playsInline style={{ maxWidth: "100%" }} /><a href={src} download={`mytrend-${jobId}.mp4`}>Download</a></div> : <p>Getting your video...</p>;
}

/** "My videos": all pages, newest first. */
export function History({ api }: { api: MytrendClient }) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [next, setNext] = useState<string | null | undefined>(undefined);        // undefined = not loaded yet
  const more = useCallback(async () => { const p = await api.listJobs({ limit: 20, cursor: next ?? null }); setJobs((j) => [...j, ...p.jobs]); setNext(p.next_cursor); }, [api, next]);
  useEffect(() => { void more(); /* first page */ // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return <ul>{jobs.map((j) => <li key={j.job_id}>{j.template_id}: {j.state} {j.state === "processing" ? `${j.progress}%` : ""}</li>)}{next ? <li><button onClick={() => void more()}>Load more</button></li> : null}</ul>;
}
