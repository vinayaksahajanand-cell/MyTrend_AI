import { useEffect, useState } from "react";
import { DevPlayer, useDevMedia, type DevMediaIndex } from "./DevMedia.tsx";
import { PRIVATE_CATEGORIES, isPrivateCandidate, privateCategory, privateUnlocked, unlockPrivate, type PrivateCategory } from "../private.ts";

// DEVELOPMENT ONLY (rendered under `import.meta.env.DEV`; the data comes from the Vite dev plugin devcatalogue.ts, read-only).
// These are template CANDIDATES from the catalogue plan, not templates a user can use: there is deliberately NO link or button into the create flow anywhere in this file.
interface Candidate {
  id: string; title: string; description: string; category: string; faces: 1 | 2; slot_labels: string[] | null;
  rights_status: string; validation: { technical: string; faces: string }; release: { active: boolean };
  preview_url: string | null; preview_kind: "video" | "image" | null; target: { width: number; height: number; max_duration_s: number } | null;
  origin: "catalogue" | "proposed" | "custom";
}
interface View { source: string; count: number; invalid: number; proposed: number; skipped: number; templates: Candidate[] }

const CATEGORIES: [string, string][] = [["all", "All"], ["trending_reels", "Trending"], ["bollywood_movie_scene", "Bollywood"], ["dance", "Dance"], ["action_hero_entry", "Action"], ["dialogue_reaction", "Dialogue"]];
const PRIVATE_TAB = "__private__";
const RIGHTS: Record<string, string> = { needs_source: "Needs source", source_found_unverified: "Source unverified", rights_cleared: "Rights cleared", restricted_private: "Restricted" };
export const categoryLabel = (c: string) => CATEGORIES.find(([v]) => v === c)?.[1] ?? (c.replace(/_/g, " ").replace(/^./, (m) => m.toUpperCase()) || c);
export const rightsLabel = (r: string) => RIGHTS[r] ?? r;
export const isValidated = (c: Candidate) => c.validation.technical === "pass" && c.validation.faces === "pass";

export function CandidateCatalogue() {
  const media = useDevMedia();
  const [view, setView] = useState<View | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cat, setCat] = useState("all");
  const [privCat, setPrivCat] = useState<PrivateCategory>("romance");
  const [unlocked, setUnlocked] = useState(() => privateUnlocked(typeof localStorage === "undefined" ? null : localStorage));
  const [gateAge, setGateAge] = useState(false);
  useEffect(() => {
    fetch("/__dev/catalogue").then(async (r) => {
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(body?.error || `HTTP ${r.status}`);
      setView(body as View);
    }).catch((e) => setError(String(e?.message || e)));
  }, []);

  if (error) return <section className="cand"><h2>Catalogue candidates (development only)</h2><p className="muted small" role="status">Not available: {error}</p></section>;
  if (!view) return <section className="cand"><h2>Catalogue candidates (development only)</h2><p className="muted small">Loading...</p></section>;
  const open = view.templates.filter((t) => !isPrivateCandidate(t));
  const priv = view.templates.filter(isPrivateCandidate);
  const privIn = (c: PrivateCategory) => priv.filter((t) => privateCategory(t.id) === c);
  const shown = cat === PRIVATE_TAB ? [] : open.filter((t) => cat === "all" || t.category === cat);
  const count = (v: string) => (v === "all" ? open.length : open.filter((t) => t.category === v).length);
  return (
    <section className="cand" data-testid="candidates" aria-label="Catalogue candidates">
      <h2>Catalogue candidates ({view.count}) <span className="pill dev">development only</span></h2>
      <p className="muted small">Planning entries from <code>{view.source}</code>{view.proposed > 0 && <> plus {view.proposed} <span className="pill">Proposed</span> entries that are not in that catalogue yet</>}. They are <strong>not templates yet</strong>: no footage, rights or validation exist, none is active, and none can be used to create a video.{view.invalid + view.skipped > 0 && ` ${view.invalid + view.skipped} malformed, duplicate or unreadable entr${view.invalid + view.skipped === 1 ? "y was" : "ies were"} skipped.`}</p>
      <div className="chips" role="tablist" aria-label="Candidate categories">
        {[...CATEGORIES, ...Array.from(new Set(open.map((x) => x.category))).filter((v) => !CATEGORIES.some(([k]) => k === v)).map((v): [string, string] => [v, categoryLabel(v)])].map(([v, label]) => (
          <button key={v} role="tab" aria-selected={cat === v} data-cat={v} onClick={() => setCat(v)}>{label} <span className="muted">{count(v)}</span></button>
        ))}
        {priv.length > 0 && <button role="tab" aria-selected={cat === PRIVATE_TAB} data-cat={PRIVATE_TAB} onClick={() => setCat(PRIVATE_TAB)}>Private (18+) <span className="muted">{unlocked ? priv.length : "locked"}</span></button>}
      </div>
      {cat === PRIVATE_TAB && !unlocked && (
        <div className="card" data-testid="cand-private-gate">
          <p>This section is for adults. Confirm that you are 18 or older to open it.</p>
          <label className="check"><input type="checkbox" checked={gateAge} onChange={(e) => setGateAge(e.target.checked)} data-gate-age /> I am 18 or older.</label>
          <button className="primary" disabled={!gateAge} data-gate-open onClick={() => { unlockPrivate(typeof localStorage === "undefined" ? null : localStorage); setUnlocked(true); }}>Open Private</button>
          <p className="muted small">A display gate only. Every video still needs each person's 18+ and photo-permission declaration, enforced by the API and worker.</p>
        </div>
      )}
      {cat === PRIVATE_TAB && unlocked && (
        <>
          <div className="chips" role="tablist" aria-label="Private categories">
            {PRIVATE_CATEGORIES.map(([c, label]) => <button key={c} role="tab" aria-selected={privCat === c} data-private-cat={c} onClick={() => setPrivCat(c)}>{label} <span className="muted">{privIn(c).length}</span></button>)}
          </div>
          {privIn(privCat).length === 0 && <p className="muted">No candidates in this category.</p>}
          <div className="grid" data-testid="cand-private-grid">{privIn(privCat).map((t) => <CandidateCard key={t.id} t={t} m={media[t.id]} />)}</div>
        </>
      )}
      {cat !== PRIVATE_TAB && shown.length === 0 && <p className="muted">No candidates in this category.</p>}
      {cat !== PRIVATE_TAB && <div className="grid">{shown.map((t) => <CandidateCard key={t.id} t={t} m={media[t.id]} />)}</div>}
    </section>
  );
}

function CandidateCard({ t, m }: { t: Candidate; m?: DevMediaIndex[string] }) {
  const validated = isValidated(t);
  const [playing, setPlaying] = useState(false);
  const openable = !!m?.video;   // only a template with an uploaded video (= in the local gallery) opens; the whole card is the click target
  const open = () => { location.hash = `#/create/${encodeURIComponent(t.id)}`; };
  return (
    <article className={`tcard cand-card${openable ? " openable" : ""}`} data-id={t.id} data-category={t.category} data-faces={t.faces}
      {...(openable ? { role: "link", tabIndex: 0, "data-open": t.id, "aria-label": `Open ${t.title}`,
        onClick: (e: React.MouseEvent) => { if (!(e.target as HTMLElement).closest("button, video, a")) open(); },
        onKeyDown: (e: React.KeyboardEvent) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); open(); } } } : {})}>
      <div className={`thumb f${t.faces}`}>
        {m?.video && playing ? <DevPlayer id={t.id} m={m} />
          : t.preview_url
          ? (t.preview_kind === "video" ? <video src={t.preview_url} muted loop playsInline controls preload="none" /> : <img src={t.preview_url} alt="" loading="lazy" />)
          : <span className="pending">Preview pending</span>}
        {m?.video && <button type="button" className="playbtn" data-play={t.id} onClick={() => setPlaying((p) => !p)}>{playing ? "Close preview" : "▶ Play preview"}</button>}
      </div>
      <div className="tbody">
        <strong>{t.title}</strong>
        <span className="small"><span className="pill">{categoryLabel(t.category)}</span> <span className="pill">{t.faces === 2 ? "Duo (2 people)" : "Solo (1 person)"}</span>{t.origin === "proposed" && <> <span className="pill proposed" title="Not in Session 3's catalogue.json yet">Proposed</span></>}</span>
        {t.faces === 2 && t.slot_labels && <span className="muted small">{t.slot_labels.join(" / ")}</span>}
        {t.description && <span className="small">{t.description}</span>}
        <span className="small badges">
          <span className={`pill ${t.rights_status === "rights_cleared" ? "ok" : "warn"}`}>{rightsLabel(t.rights_status)}</span>
          <span className={`pill ${validated ? "ok" : "warn"}`}>{validated ? "Validated" : "Not validated"}</span>
          {openable ? <span className="pill ok" title="Has an uploaded video: it opens in your localhost gallery">Live locally</span> : <span className={`pill ${t.release.active ? "ok" : "warn"}`} title="Production switch in catalogue.json">{t.release.active ? "Active" : "Inactive"}</span>}
        </span>
        {openable && <span className="small openhint">Click the card to open →</span>}
        {t.target && <span className="muted small">{t.target.width}x{t.target.height} · up to {t.target.max_duration_s} s</span>}
      </div>
    </article>
  );
}
