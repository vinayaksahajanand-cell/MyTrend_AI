import { useCallback, useEffect, useRef, useState } from "react";
import type { Job, Template } from "../api/mytrend_client.ts";
import { api, explain, MytrendApiError } from "../api.ts";

const STATE_LABEL: Record<Job["state"], string> = { queued: "Waiting", processing: "Creating", completed: "Ready", failed: "Failed" };
/** A completed job whose video passed the retention period (the API says when: video_expires_at) is shown as Expired: its link would answer 410. */
const expired = (j: Job) => j.state === "completed" && typeof j.video_expires_at === "number" && j.video_expires_at * 1000 < Date.now();

/** "My videos": newest first, all pages, titles from the template catalog; active jobs refresh by themselves. */
export function HistoryScreen() {
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [titles, setTitles] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [more, setMore] = useState(false);
  const deleted = useRef<Set<string>>(new Set());                                // ids deleted in this session: a slower refresh that still lists them must not bring them back
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [rowError, setRowError] = useState<Record<string, string>>({});
  const [bulk, setBulk] = useState<"idle" | "confirm" | "busy">("idle");
  const [bulkError, setBulkError] = useState<string | null>(null);
  const live = (rows: Job[]) => rows.filter((j) => !deleted.current.has(j.job_id));

  const loadFirst = useCallback(() => api.listJobs({ limit: 20 }).then((p) => { setJobs((old) => live(old && old.length > p.jobs.length ? [...p.jobs, ...old.slice(p.jobs.length)] : p.jobs)); setNext((n) => (n === null ? p.next_cursor : n)); }, (e) => setError(explain(e).message)), []);
  useEffect(() => { void loadFirst(); api.listTemplates().then((t: Template[]) => setTitles(Object.fromEntries(t.map((x) => [x.id, x.title]))), () => undefined); }, [loadFirst]);
  const active = !!jobs?.some((j) => j.state === "queued" || j.state === "processing");
  useEffect(() => { if (!active) return; const t = setInterval(() => void loadFirst(), 3000); return () => clearInterval(t); }, [active, loadFirst]);

  async function loadMore() {
    if (!next) return;
    setMore(true);
    try { const p = await api.listJobs({ limit: 20, cursor: next }); setJobs((j) => live([...(j ?? []), ...p.jobs])); setNext(p.next_cursor); }
    catch (e) { setError(explain(e).message); } finally { setMore(false); }
  }

  /** "Delete all my videos": every finished video and history entry of this user (the sign-in account is not touched). The list empties only after the API said 200; a 409 (a video is still being created) or 503 keeps everything and says so. */
  async function removeAll() {
    setBulk("busy"); setBulkError(null);
    try { await api.deleteAllJobs(); } catch (e) { setBulkError(explain(e).message); setBulk("idle"); return; }
    setJobs([]); setNext(null); setConfirming(null); setBulk("idle");
  }

  /** Deletes the video AND the history entry. The row disappears only when the API said 204 (or 404: already gone). A 503 keeps the row and says so: nothing is guaranteed deleted, repeating is safe. */
  async function remove(id: string) {
    setBusy(id); setRowError(({ [id]: _drop, ...rest }) => rest);
    try {
      await api.deleteJob(id);
    } catch (e) {
      if (!(e instanceof MytrendApiError && e.code === "NOT_FOUND")) { setRowError((r) => ({ ...r, [id]: explain(e).message })); setBusy(null); return; }
    }
    deleted.current.add(id);
    setJobs((j) => (j ?? []).filter((x) => x.job_id !== id)); setConfirming(null); setBusy(null);
  }

  if (error) return <div className="card"><p role="alert" className="error">{error}</p><button className="primary" onClick={() => { setError(null); void loadFirst(); }}>Try again</button></div>;
  if (!jobs) return <p className="muted">Loading...</p>;
  return (
    <>
      <h1>My videos</h1>
      {jobs.length === 0 && <div className="card"><p>No videos yet.</p><a className="btn primary" href="#/">Make your first video</a></div>}
      <ul className="history">
        {jobs.map((j) => (
          <li key={j.job_id}>
            <a href={`#/job/${j.job_id}`}>
              <strong>{titles[j.template_id] ?? j.template_id}</strong>
              <span className={`pill ${expired(j) ? "failed" : j.state}`}>{expired(j) ? "Expired" : STATE_LABEL[j.state]}{j.state === "processing" ? ` ${j.progress}%` : ""}</span>
              <span className="muted small">{new Date(j.created_at * 1000).toLocaleString()}</span>
              {j.state === "failed" && <span className="small error">{j.message}</span>}
            </a>
            {(j.state === "completed" || j.state === "failed") && (confirming === j.job_id ? (
              <span className="small" role="group" aria-label="Confirm delete">
                Delete this video and remove it from My videos?{" "}
                <button className="primary" disabled={busy === j.job_id} onClick={() => void remove(j.job_id)}>{busy === j.job_id ? "Deleting..." : "Yes, delete"}</button>{" "}
                <button disabled={busy === j.job_id} onClick={() => { setConfirming(null); setRowError(({ [j.job_id]: _drop, ...rest }) => rest); }}>Keep it</button>
              </span>
            ) : <button className="small" onClick={() => { setConfirming(j.job_id); setRowError(({ [j.job_id]: _drop, ...rest }) => rest); }}>Delete</button>)}
            {rowError[j.job_id] && <span role="alert" className="small error">{rowError[j.job_id]}</span>}
          </li>
        ))}
      </ul>
      {next && <button className="primary" disabled={more} onClick={loadMore}>{more ? "Loading..." : "Load more"}</button>}
      {jobs.length > 0 && (
        <p className="small">
          {bulk === "idle" ? <button onClick={() => { setBulk("confirm"); setBulkError(null); }}>Delete all my videos</button> : (
            <span role="group" aria-label="Confirm delete all">
              Delete ALL your videos and remove them from My videos? This cannot be undone.{" "}
              <button className="primary" disabled={bulk === "busy"} onClick={() => void removeAll()}>{bulk === "busy" ? "Deleting..." : "Yes, delete all"}</button>{" "}
              <button disabled={bulk === "busy"} onClick={() => setBulk("idle")}>Keep them</button>
            </span>
          )}
          {bulkError && <span role="alert" className="error"> {bulkError}</span>}
        </p>
      )}
    </>
  );
}
