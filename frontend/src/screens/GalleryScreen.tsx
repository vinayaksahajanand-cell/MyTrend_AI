import { useEffect, useState } from "react";
import type { Template } from "../api/mytrend_client.ts";
import { api, explain } from "../api.ts";

type Filter = "all" | 1 | 2;
const isTest = (t: Template) => /^test:/i.test(t.title) || t.id.startsWith("mock_fail_");

export function GalleryScreen() {
  const [templates, setTemplates] = useState<Template[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [showTests, setShowTests] = useState(false);
  const load = () => { setError(null); api.listTemplates().then(setTemplates, (e) => setError(explain(e).message)); };
  useEffect(load, []);

  if (error) return <div className="card"><p role="alert" className="error">{error}</p><button className="primary" onClick={load}>Try again</button></div>;
  if (!templates) return <p className="muted">Loading templates...</p>;
  const real = templates.filter((t) => !isTest(t) && (filter === "all" || t.faces === filter));
  const tests = templates.filter(isTest);
  return (
    <>
      <h1>Choose a trend</h1>
      <div className="tabs" role="tablist">
        {([["all", "All"], [1, "One person"], [2, "Two people"]] as [Filter, string][]).map(([f, label]) => (
          <button key={String(f)} role="tab" aria-selected={filter === f} onClick={() => setFilter(f)}>{label}</button>
        ))}
      </div>
      {real.length === 0 && <p className="muted">No templates here yet.</p>}
      <div className="grid">{real.map((t) => <TemplateCard key={t.id} t={t} />)}</div>
      {import.meta.env.DEV && tests.length > 0 && (
        <details className="dev" open={showTests} onToggle={(e) => setShowTests((e.target as HTMLDetailsElement).open)}>
          <summary>Developer test templates (always fail, to try the error screens)</summary>
          <div className="grid">{tests.map((t) => <TemplateCard key={t.id} t={t} />)}</div>
        </details>
      )}
    </>
  );
}

function TemplateCard({ t }: { t: Template }) {
  return (
    <a className="tcard" href={`#/create/${encodeURIComponent(t.id)}`}>
      <div className={`thumb f${t.faces}`}>
        {t.preview_url ? <img src={t.preview_url} alt="" loading="lazy" /> : <span aria-hidden="true">{t.faces === 2 ? "👥" : "🎬"}</span>}
      </div>
      <div className="tbody">
        <strong>{t.title}</strong>
        <span className="muted small">{t.faces === 2 ? "Two people" : "One person"} · {t.duration_s} s · {t.width >= t.height ? "landscape" : "portrait"}</span>
        {t.description && <span className="small">{t.description}</span>}
      </div>
    </a>
  );
}
