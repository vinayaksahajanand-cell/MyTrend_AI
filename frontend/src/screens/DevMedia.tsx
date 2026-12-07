import { useEffect, useState } from "react";

// DEVELOPMENT ONLY (the data comes from the Vite dev plugin devmedia.ts, localhost only): the poster image and the video of templates the owner uploaded through the dev admin.
// Nothing here exists in a production build: every use is behind `import.meta.env.DEV`.
export type DevMediaIndex = Record<string, { poster: boolean; video: boolean; v: string }>;

export function useDevMedia(): DevMediaIndex {
  const [idx, setIdx] = useState<DevMediaIndex>({});
  useEffect(() => {
    if (!import.meta.env.DEV) return;
    let live = true;
    fetch("/__dev/media/index").then((r) => (r.ok ? r.json() : {})).then((j) => { if (live) setIdx(j && typeof j === "object" ? (j as DevMediaIndex) : {}); }, () => undefined);
    return () => { live = false; };
  }, []);
  return idx;
}

export const posterUrl = (id: string, m: { v: string }) => `/__dev/media/${encodeURIComponent(id)}/poster?v=${m.v}`;
export const videoUrl = (id: string, m: { v: string }) => `/__dev/media/${encodeURIComponent(id)}/video?v=${m.v}`;

/** The uploaded template video with controls (and its poster until played). */
export function DevPlayer({ id, m }: { id: string; m: DevMediaIndex[string] }) {
  return <video className="devplayer" controls playsInline preload="metadata" poster={m.poster ? posterUrl(id, m) : undefined} src={videoUrl(id, m)} data-testid="dev-player" />;
}
