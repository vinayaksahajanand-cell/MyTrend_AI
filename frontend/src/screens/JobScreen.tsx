import { useEffect, useState } from "react";
import type { Job } from "../api/mytrend_client.ts";
import { api, explain, MOCK_MODE, MytrendApiError } from "../api.ts";

/** Progress -> video preview + download; failures show the API's own message and the right next step. */
export function JobScreen({ jobId }: { jobId: string }) {
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [link, setLink] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [videoDeleted, setVideoDeleted] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [waited, setWaited] = useState(0);                                       // seconds on this screen: long waits get a reassuring note (real generation has a cold start)
  useEffect(() => { const t0 = Date.now(); const i = setInterval(() => setWaited(Math.floor((Date.now() - t0) / 1000)), 5000); return () => clearInterval(i); }, [jobId]);

  useEffect(() => {
    const stop = new AbortController();
    setError(null);
    api.waitForJob(jobId, { signal: stop.signal, onUpdate: setJob }).catch((e) => { if (!(e instanceof MytrendApiError && e.code === "CANCELLED")) setError(explain(e).message); });
    const visible = () => { if (document.visibilityState === "visible") api.getJob(jobId).then(setJob, () => undefined); };       // refresh at once when the tab comes back
    document.addEventListener("visibilitychange", visible);
    return () => { stop.abort(); document.removeEventListener("visibilitychange", visible); };
  }, [jobId, attempt]);

  useEffect(() => {
    if (job?.state !== "completed") return;
    api.getVideoLink(jobId).then((l) => setLink(l.download_url), (e) => { if (e instanceof MytrendApiError && e.code === "VIDEO_UNAVAILABLE") setGone(true); else setError(explain(e).message); });   // links are short-lived: asked for when needed, never stored
  }, [jobId, job?.state, attempt]);

  /** "video": delete only the file (the job stays in My videos as expired). "job": delete the video AND the history entry. Shown as done only after the API said 204 (404 = already gone). */
  async function remove(what: "video" | "job") {
    setDeleting(true); setDeleteError(null);
    try {
      if (what === "video") await api.deleteJobVideo(jobId); else await api.deleteJob(jobId);
    } catch (e) {
      if (!(e instanceof MytrendApiError && e.code === "NOT_FOUND")) { setDeleteError(explain(e).message); setDeleting(false); return; }
      what = "job";
    }
    setDeleting(false); setDeleteOpen(false); setLink(null);
    if (what === "job") location.hash = "#/history"; else setVideoDeleted(true);
  }

  if (error) return <div className="card"><p role="alert" className="error">{error}</p><button className="primary" onClick={() => setAttempt((n) => n + 1)}>Try again</button> <a href="#/history">My videos</a></div>;
  if (!job) return <p className="muted">Loading...</p>;

  if (job.state === "failed") {
    return (
      <div className="card" role="alert">
        <h1>We couldn't make this video</h1>
        <p className="error">{job.message}</p>
        <p className="muted">{job.category === "photo" ? "The photo needs to be changed: choose a clear, front-facing photo of one adult." : "This was a problem on our side."}</p>
        {job.category === "service" && job.can_retry === false ? <p className="muted small">Please contact support if it keeps happening.</p> : null}
        <p><a className="btn primary" href={`#/create/${encodeURIComponent(job.template_id)}`}>{job.category === "photo" ? "Try with a new photo" : "Try again"}</a> <a href="#/">Choose another template</a></p>
      </div>
    );
  }
  if (job.state !== "completed") {
    return (
      <div className="card center">
        <h1>{job.state === "queued" ? "You're in line" : "Creating your video"}</h1>
        <progress value={job.progress} max={100} aria-label="Video progress" />
        <p>{job.progress}% · {job.message}</p>
        <p className="muted small">You can leave this page; the video will be in My videos.</p>
        {waited > 45 && <p className="muted small" aria-live="polite">{job.state === "queued" ? "Starting our video engine: the first video after a quiet period can take a few minutes." : "Real videos take a minute or two. Thanks for waiting."}</p>}
      </div>
    );
  }
  if (videoDeleted) return <div className="card"><h1>Video deleted</h1><p className="muted">It stays in My videos as an expired entry.</p><p><a className="btn primary" href="#/history">My videos</a> <a href="#/">Make a new one</a></p></div>;
  if (gone) return <div className="card"><h1>This video is no longer available</h1><p><a href="#/">Make a new one</a></p></div>;
  return (
    <div className="card center">
      <h1>Your video is ready</h1>
      {MOCK_MODE && <p className="muted small" role="note">Demo mode: this is a sample clip, not a video made from your photo.</p>}
      {link ? (
        <>
          <video src={link} controls playsInline preload="metadata" />
          {typeof job.video_expires_at === "number" && <p className="muted small" data-testid="expiry">Available until {new Date(job.video_expires_at * 1000).toLocaleDateString()}. Download it to keep it.</p>}
          <p><a className="btn primary" href={link} download={`mytrend-${jobId}.mp4`}>Download video</a> <a href="#/">Make another</a></p>
          {!deleteOpen ? <p><button className="small" onClick={() => setDeleteOpen(true)}>Delete...</button></p> : (
            <div role="group" aria-label="Delete this video">
              <p className="small">What would you like to delete?</p>
              <p><button disabled={deleting} onClick={() => void remove("video")}>Delete the video only (it stays in My videos as expired)</button></p>
              <p><button className="primary" disabled={deleting} onClick={() => void remove("job")}>Delete the video and remove it from My videos</button></p>
              <p><button disabled={deleting} onClick={() => setDeleteOpen(false)}>Keep it</button></p>
              {deleteError && <p role="alert" className="error small">{deleteError}</p>}
            </div>
          )}
        </>
      ) : <p className="muted">Getting your video...</p>}
    </div>
  );
}
