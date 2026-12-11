import { useEffect, useState } from "react";
import type { Template } from "../api/mytrend_client.ts";
import { API_BASE, api, explain } from "../api.ts";
import { previewIsImage, previewSrc } from "../preview.ts";
import { DevPlayer, posterUrl, useDevMedia, type DevMediaIndex } from "./DevMedia.tsx";
import { CandidateCatalogue } from "./CandidateCatalogue.tsx";
import { PRIVATE_CATEGORIES, lockPrivate, privateUnlocked, splitPrivate, unlockPrivate, type PrivateCategory } from "../private.ts";
import { categoryCounts, categoryLabel } from "../categories.ts";

type Filter = "all" | 1 | 2;
const isTest = (t: Template) => /^test:/i.test(t.title) || t.id.startsWith("mock_fail_");

export function GalleryScreen() {
  const [templates, setTemplates] = useState<Template[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [catFilter, setCatFilter] = useState("all");            // "all" or a category id taken from the templates the API returned
  const [showTests, setShowTests] = useState(false);
  const [privCat, setPrivCat] = useState<PrivateCategory>("romance");
  const [unlocked, setUnlocked] = useState(() => privateUnlocked(typeof localStorage === "undefined" ? null : localStorage));
  const [gateAge, setGateAge] = useState(false);
  const media = useDevMedia();
  const load = () => { setError(null); api.listTemplates().then(setTemplates, (e) => setError(explain(e).message)); };
  useEffect(load, []);

  if (error) return <div className="card"><p role="alert" className="error">{error}</p><button className="primary" onClick={load}>Try again</button></div>;
  if (!templates) return <p className="muted">Loading templates...</p>;
  const tests = templates.filter(isTest);
  const { main, priv } = splitPrivate(templates.filter((t) => !isTest(t)));
  const cats = categoryCounts(main);
  const activeCat = cats.some((c) => c.id === catFilter) ? catFilter : "all";           // a category that no longer exists falls back to All
  const real = main.filter((t) => (filter === "all" || t.faces === filter) && (activeCat === "all" || t.category === activeCat));
  const privShown = priv[privCat].filter((t) => filter === "all" || t.faces === filter);
  const privCount = priv.romance.length + priv.kissing.length;
  return (
    <>
      <div className="hero">
        <h1>Choose a trend</h1>
        <p className="muted">Pick a template, add your photo, and get your own video in minutes.</p>
      </div>
      <div className="tabs" role="tablist">
        {([["all", "All"], [1, "One person"], [2, "Two people"]] as [Filter, string][]).map(([f, label]) => (
          <button key={String(f)} role="tab" aria-selected={filter === f} onClick={() => setFilter(f)}>{label}</button>
        ))}
      </div>
      {cats.length > 0 && (
        <div className="chips cats" role="tablist" aria-label="Categories" data-testid="category-chips">
          <button role="tab" aria-selected={activeCat === "all"} onClick={() => setCatFilter("all")}>All categories</button>
          {cats.map((c) => <button key={c.id} role="tab" aria-selected={activeCat === c.id} data-cat={c.id} onClick={() => setCatFilter(c.id)}>{categoryLabel(c.id)} <span className="count">{c.count}</span></button>)}
        </div>
      )}
      {real.length === 0 && <p className="muted empty">No templates here yet.</p>}
      <div className="grid">{real.map((t) => <TemplateCard key={t.id} t={t} m={media[t.id]} />)}</div>
      {privCount > 0 && (
        <section className="private" data-testid="private-section" aria-label="Private">
          <h2>Private</h2>
          {!unlocked ? (
            <div className="card" data-testid="private-gate">
              <p>This section is for adults. Confirm that you are 18 or older to open it.</p>
              <label className="check"><input type="checkbox" checked={gateAge} onChange={(e) => setGateAge(e.target.checked)} data-gate-age /> I am 18 or older.</label>
              <button className="primary" disabled={!gateAge} data-gate-open onClick={() => { unlockPrivate(typeof localStorage === "undefined" ? null : localStorage); setUnlocked(true); }}>Open Private</button>
              <p className="muted small">Every video still needs each person's 18+ and photo-permission declaration on the create screen.</p>
            </div>
          ) : (
            <>
              <p className="muted small">Romance and kissing templates, kept apart from the main trends. The same 18+ and photo-permission declarations apply to every person, as for all templates. <button className="link" data-gate-lock onClick={() => { lockPrivate(typeof localStorage === "undefined" ? null : localStorage); setUnlocked(false); setGateAge(false); }}>Lock</button></p>
              <div className="tabs" role="tablist" aria-label="Private categories">
                {PRIVATE_CATEGORIES.map(([c, label]) => (
                  <button key={c} role="tab" aria-selected={privCat === c} data-private-cat={c} onClick={() => setPrivCat(c)}>{label} <span className="muted">{priv[c].length}</span></button>
                ))}
              </div>
              {privShown.length === 0 && <p className="muted">No templates in this category yet.</p>}
              <div className="grid">{privShown.map((t) => <TemplateCard key={t.id} t={t} m={media[t.id]} />)}</div>
            </>
          )}
        </section>
      )}
      {import.meta.env.DEV && tests.length > 0 && (
        <details className="dev" open={showTests} onToggle={(e) => setShowTests((e.target as HTMLDetailsElement).open)}>
          <summary>Developer test templates (always fail, to try the error screens)</summary>
          <div className="grid">{tests.map((t) => <TemplateCard key={t.id} t={t} />)}</div>
        </details>
      )}
      {import.meta.env.DEV && <CandidateCatalogue />}
    </>
  );
}

function TemplateCard({ t, m }: { t: Template; m?: DevMediaIndex[string] }) {
  const [playing, setPlaying] = useState(false);
  const [previewFailed, setPreviewFailed] = useState(false);
  const src = previewFailed ? null : previewSrc(t.preview_url, API_BASE);
  return (
    <a className="tcard" href={`#/create/${encodeURIComponent(t.id)}`}>
      <div className={`thumb f${t.faces}`}>
        {import.meta.env.DEV && m?.video && playing ? <span onClick={(e) => e.preventDefault()}><DevPlayer id={t.id} m={m} /></span>
          : src && previewIsImage(src) ? <img src={src} alt="" loading="lazy" onError={() => setPreviewFailed(true)} />
          : src ? <video src={`${src}#t=0.1`} muted loop playsInline preload="metadata" aria-hidden="true" data-testid="preview-video" onError={() => setPreviewFailed(true)}
              onMouseEnter={(e) => { void e.currentTarget.play().catch(() => undefined); }} onMouseLeave={(e) => { e.currentTarget.pause(); }} />
          : import.meta.env.DEV && m?.poster ? <img src={posterUrl(t.id, m)} alt="" loading="lazy" />
          : <span aria-hidden="true">{t.faces === 2 ? "👥" : "🎬"}</span>}
        {import.meta.env.DEV && m?.video && <button type="button" className="playbtn" data-play={t.id} onClick={(e) => { e.preventDefault(); e.stopPropagation(); setPlaying((p) => !p); }}>{playing ? "Close preview" : "▶ Play preview"}</button>}
      </div>
      <div className="tbody">
        <strong>{t.title}</strong>
        <span className="muted small">{t.faces === 2 ? "Two people" : "One person"} · {t.duration_s} s · {t.width === t.height ? "square" : t.width > t.height ? "landscape" : "portrait"}</span>
        {t.description && <span className="small">{t.description}</span>}
        <span className="tfoot">{t.category ? <span className="pill cat">{categoryLabel(t.category)}</span> : <span />}<span className="usehint">Use this template →</span></span>
      </div>
    </a>
  );
}
