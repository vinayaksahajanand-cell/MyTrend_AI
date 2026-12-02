import { useCallback, useEffect, useState } from "react";
import type { Job, Template } from "../api/mytrend_client.ts";
import { api, explain } from "../api.ts";

const STATE_LABEL: Record<Job["state"], string> = { queued: "Waiting", processing: "Creating", completed: "Ready", failed: "Failed" };

/** "My videos": newest first, all pages, titles from the template catalog; active jobs refresh by themselves. */
export function HistoryScreen() {
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [titles, setTitles] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [more, setMore] = useState(false);

  const loadFirst = useCallback(() => api.listJobs({ limit: 20 }).then((p) => { setJobs((old) => (old && old.length > p.jobs.length ? [...p.jobs, ...old.slice(p.jobs.length)] : p.jobs)); setNext((n) => (n === null ? p.next_cursor : n)); }, (e) => setError(explain(e).message)), []);
  useEffect(() => { void loadFirst(); api.listTemplates().then((t: Template[]) => setTitles(Object.fromEntries(t.map((x) => [x.id, x.title]))), () => undefined); }, [loadFirst]);
  const active = !!jobs?.some((j) => j.state === "queued" || j.state === "processing");
  useEffect(() => { if (!active) return; const t = setInterval(() => void loadFirst(), 3000); return () => clearInterval(t); }, [active, loadFirst]);

  async function loadMore() {
    if (!next) return;
    setMore(true);
    try { const p = await api.listJobs({ limit: 20, cursor: next }); setJobs((j) => [...(j ?? []), ...p.jobs]); setNext(p.next_cursor); }
    catch (e) { setError(explain(e).message); } finally { setMore(false); }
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
              <span className={`pill ${j.state}`}>{STATE_LABEL[j.state]}{j.state === "processing" ? ` ${j.progress}%` : ""}</span>
              <span className="muted small">{new Date(j.created_at * 1000).toLocaleString()}</span>
              {j.state === "failed" && <span className="small error">{j.message}</span>}
            </a>
          </li>
        ))}
      </ul>
      {next && <button className="primary" disabled={more} onClick={loadMore}>{more ? "Loading..." : "Load more"}</button>}
    </>
  );
}
