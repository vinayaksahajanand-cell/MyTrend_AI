// Mytrend_AI Partner API: server-side example (Node 20+, no dependencies). Run: node partner_example.ts selfie.jpg <template_id>
// SERVER ONLY. The partner key must never reach a browser or mobile app.
// STATUS: the API is LOCAL ONLY today (http://localhost:8787 on the owner's machine). There is no public production URL yet.
import { readFile, writeFile } from "node:fs/promises";

const BASE_URL = process.env.MYTREND_API_BASE_URL ?? "http://localhost:8787";   // set by the owner's instructions; never invent one
const KEY = process.env.MYTREND_PARTNER_KEY;                                    // read from the environment / secret store, never hard-coded
if (!KEY) throw new Error("Set MYTREND_PARTNER_KEY (see README.md, section 4)");

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public category: string, public retryAfter: number | null, public requestId: string | null) { super(message); }
}
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function call(path: string, endUser: string, init: RequestInit = {}) {
  const res = await fetch(BASE_URL + path, { ...init, headers: { Authorization: `Bearer ${KEY}`, "X-Mytrend-End-User": endUser, ...(init.headers as object) } });
  const body: any = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = body?.error ?? {};
    throw new ApiError(res.status, e.code ?? "UNKNOWN", e.message ?? `HTTP ${res.status}`, e.category ?? "service", Number(res.headers.get("retry-after")) || null, res.headers.get("x-request-id"));
  }
  return { status: res.status, body };
}

/** Retries only rate limits (429 RATE_LIMITED, waiting exactly Retry-After) and 503. Never retries a rule failure (422): the user must fix the photo. */
async function withRetry<T>(fn: () => Promise<T>, tries = 4): Promise<T> {
  for (let i = 1; ; i++) {
    try { return await fn(); } catch (e) {
      const err = e as ApiError;
      const retryable = err.code === "RATE_LIMITED" || err.status === 503;
      if (!retryable || i >= tries) throw e;
      await sleep((err.retryAfter ?? 2 * i) * 1000);
    }
  }
}

/** Our templates with everything needed to show them: id, title, description, faces/type (solo|duo), category, preview_url, slot_labels. Optional filters: category, faces (1|2). */
export const listTemplates = (endUser: string, f: { category?: string; faces?: 1 | 2 } = {}) =>
  withRetry(async () => (await call("/v1/templates" + (Object.keys(f).length ? "?" + new URLSearchParams(Object.entries(f).map(([k, v]) => [k, String(v)])) : ""), endUser)).body.templates as any[]);

/** `userConfirmed18Plus` must be true ONLY if YOUR user really confirmed in your UI that they are 18+ and that every person in the photo agrees. */
export async function createJob(endUser: string, templateId: string, photo: Uint8Array<ArrayBuffer>, opts: { userConfirmed18Plus: boolean; userHasRights?: boolean; person2HasRights?: boolean; photo2?: Uint8Array<ArrayBuffer>; person2Confirmed18Plus?: boolean }) {
  if (!opts.userConfirmed18Plus) throw new Error("Do not call the API without the user's 18+ and consent confirmation");
  const fd = new FormData();
  fd.append("template_id", templateId);
  fd.append("age_confirmed", "true");                                           // exactly the string "true"
  if (opts.userHasRights) fd.append("rights_confirmed", "true");               // "I own this face / have permission from the person shown": only when the user said so; REQUIRED once the deployment has a consent wording
  fd.append("photo", new Blob([photo], { type: "image/jpeg" }), "photo.jpg");   // JPEG or PNG, <= 10 MB, 256-4096 px per side
  if (opts.photo2) {                                                            // two-person templates only
    if (!opts.person2Confirmed18Plus) throw new Error("Person 2 must also confirm 18+ and consent");
    fd.append("age_confirmed_2", "true");
    if (opts.person2HasRights) fd.append("rights_confirmed_2", "true");
    fd.append("photo_2", new Blob([opts.photo2], { type: "image/jpeg" }), "photo2.jpg");
  }
  const r = await withRetry(() => call("/v1/jobs", endUser, { method: "POST", body: fd }));   // do NOT set Content-Type yourself
  return { job: r.body.job, created: r.status === 202 };                        // 200 + created:false = an identical job already exists
}

/** Polls every 2 s (5 s after the first minute) until completed or failed. Honors Retry-After. */
export async function waitForJob(endUser: string, jobId: string) {
  const t0 = Date.now();
  for (;;) {
    const job = (await withRetry(() => call(`/v1/jobs/${jobId}`, endUser))).body;
    if (job.state === "completed" || job.state === "failed") return job;
    await sleep(Date.now() - t0 > 60_000 ? 5000 : 2000);
  }
}

/** The video link is temporary: ask again when you need it, do not store it. */
export async function downloadVideo(endUser: string, jobId: string, outFile: string) {
  const link = (await withRetry(() => call(`/v1/jobs/${jobId}/video`, endUser))).body;
  const res = await fetch(new URL(link.download_url, BASE_URL));                // the link is already signed: no key needed for the download
  if (!res.ok) throw new Error(`download failed (${res.status})`);
  await writeFile(outFile, Buffer.from(await res.arrayBuffer()));               // keep the visible "AI Generated" label: do not crop, cover or re-encode
}

// ---- demo ---------------------------------------------------------------------------------------------------------------------------
if (process.argv[1]?.endsWith("partner_example.ts")) {
  const [selfie, templateId] = process.argv.slice(2);
  const endUser = "demo-user-1";                                                // YOUR id for the person using your app (opaque string)
  try {
    if (!selfie) { console.log((await listTemplates(endUser)).map((t) => `${t.id}  ${t.type}  ${t.category ?? "-"}  ${t.title}`).join("\n")); process.exit(0); }
    const { job } = await createJob(endUser, templateId, await readFile(selfie), { userConfirmed18Plus: true });   // true only after a REAL confirmation from your user
    const done = await waitForJob(endUser, job.job_id);
    if (done.state === "failed") { console.error(`Failed (${done.category}): ${done.message}`); process.exit(1); }
    await downloadVideo(endUser, job.job_id, `${job.job_id}.mp4`);
    console.log("saved", `${job.job_id}.mp4`);
  } catch (e) {
    const err = e as ApiError;
    if (err.code === "AGE_NOT_CONFIRMED") console.error("Ask your user to confirm 18+ and consent:", err.message);
    else if (err.category === "photo") console.error("Ask for a different photo:", err.message);
    else console.error(`Try later (${err.code}, request ${err.requestId ?? "n/a"}):`, err.message);
    process.exit(1);
  }
}
