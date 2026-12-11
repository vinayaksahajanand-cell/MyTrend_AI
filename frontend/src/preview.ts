// A template's preview_url is an https URL (CDN) or a path on the API itself ("/v1/templates/<id>/preview", a video). Pure helpers so the gallery can show either.
const IMAGE_RE = /\.(jpe?g|png|webp|gif|avif)(\?|#|$)/i;

/** Absolute http(s) URL for a preview, resolving a path against the API base URL; null for anything else (a javascript: or data: URL is never used). */
export function previewSrc(url: string | null | undefined, apiBase: string): string | null {
  if (!url) return null;
  try {
    const u = new URL(url, apiBase.replace(/\/*$/, "/"));
    return u.protocol === "http:" || u.protocol === "https:" ? u.toString() : null;
  } catch { return null; }
}
/** Image file names are shown with <img>; everything else (the API's preview route, .mp4) is a video. */
export const previewIsImage = (src: string): boolean => IMAGE_RE.test(src);
