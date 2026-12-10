// Mytrend_AI API client (TypeScript). Source of truth for the JavaScript copy `mytrend_client.mjs` (generated from this file: `npm run build:examples` in web/).
// Works in browsers, React Native (see the note at createJob) and Node 20+. No dependencies. It talks ONLY to the Mytrend API: the app never needs RunPod keys, storage keys or
// database access, just API_BASE_URL and the signed-in user's access token. Never put tokens or keys in source control.
//
// Kept compatible with Node's native TypeScript support (no enums, no parameter properties, explicit .ts imports) so `node demo.ts` runs as is.

export type JobState = "queued" | "processing" | "completed" | "failed";
export type ErrorCategory = "photo" | "service";

export interface Template {
  id: string;
  title: string;
  description?: string;
  faces: 1 | 2;                                 // 1 = one person (one photo), 2 = two people (two photos, two 18+ confirmations)
  type?: "solo" | "duo";                         // the same fact as `faces`, in words
  category?: string | null;                     // e.g. dance, trending, movie_scene (a machine value; map it to your own label); null when the template has none
  duration_s: number;
  width: number;
  height: number;
  preview_url: string | null;
  slot_labels?: [string, string];               // two-person templates only: who is person 1 (photo) and person 2 (photo_2)
}

export interface Job {
  job_id: string;
  template_id: string;
  state: JobState;
  progress: number;                             // 0..100
  message: string;                              // fixed user-safe text: show it as is
  created_at: number;                           // Unix seconds (decimal)
  finished_at: number | null;
  category?: ErrorCategory;                     // only when failed
  can_retry?: boolean;                          // only when failed
  video_expires_at?: number;                    // only when completed and the server announces a retention period: Unix seconds after which the video link answers 410 (show 'available until')
}

export interface VideoLink { download_url: string; expires_at: number; content_type: "video/mp4" }
export interface JobPage { jobs: Job[]; next_cursor: string | null }
export interface UploadProgress { loaded: number; total: number; fraction: number }

/** What a failed request looks like to the app. `code` is stable (see openapi.yaml ErrorCode); `message` is safe to show; client-side problems use code NETWORK or CANCELLED (status 0). */
export class MytrendApiError extends Error {
  status: number;
  code: string;
  category: ErrorCategory;
  requestId: string | null;
  retryAfterSeconds: number | null;             // RATE_LIMITED: how long to wait (the Retry-After header), else null
  constructor(status: number, code: string, message: string, category: ErrorCategory, requestId: string | null, retryAfterSeconds: number | null = null) {
    super(message);
    this.retryAfterSeconds = retryAfterSeconds;
    this.name = "MytrendApiError";
    this.status = status;
    this.code = code;
    this.category = category;
    this.requestId = requestId;                 // quote it when reporting a problem (X-Request-Id header)
  }
  /** true when the USER can fix it (retake a photo, tick the 18+ box); false when it is on our side or a retry later. */
  get userCanFix(): boolean { return this.category === "photo"; }
}

export interface CreateJobInput {
  templateId: string;
  photo: Blob;                                  // person 1 (or the only person)
  photo2?: Blob;                                // person 2: two-person templates ONLY
  ageConfirmed: boolean;                        // the user ticked "I am 18 or older and this photo shows me"
  rightsConfirmed?: boolean;                    // the user ticked "I own this face / I have permission from the person shown" (the wording is yours; production needs the owner/legal-approved text). Sent only when true: never assumed
  rightsConfirmed2?: boolean;                   // two-person templates ONLY: the same declaration for person 2
  ageConfirmed2?: boolean;                      // two-person templates ONLY: the second person ticked it too
  onUploadProgress?: (p: UploadProgress) => void;   // switches to XMLHttpRequest, because fetch cannot report upload progress
  signal?: AbortSignal;
}

export interface ClientOptions {
  baseUrl: string;                              // API_BASE_URL, e.g. http://localhost:8787 (no trailing slash needed)
  getToken: () => string | Promise<string>;     // the CURRENT access token of the signed-in user
  refreshToken?: () => Promise<string>;         // optional: called ONCE after a 401, then the request is retried with the new token
  fetchImpl?: typeof fetch;                     // tests / custom networking
  xhrFactory?: () => XMLHttpRequest;            // tests
}

export interface WaitOptions {
  onUpdate?: (job: Job) => void;
  signal?: AbortSignal;
  pollMs?: number;                              // default 2000 for the first minute, then 5000
  slowPollMs?: number;
  slowAfterMs?: number;
  maxTransientErrors?: number;                  // network/503 errors tolerated in a row while polling (default 5)
}

const sleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    if (signal?.aborted) return reject(new MytrendApiError(0, "CANCELLED", "Cancelled.", "service", null));
    const t = setTimeout(() => { signal?.removeEventListener("abort", onAbort); resolve(); }, ms);
    const onAbort = () => { clearTimeout(t); reject(new MytrendApiError(0, "CANCELLED", "Cancelled.", "service", null)); };
    signal?.addEventListener("abort", onAbort, { once: true });
  });

function toError(status: number, body: any, headers: { get(n: string): string | null }): MytrendApiError {
  const e = body && typeof body === "object" && body.error ? body.error : {};
  const ra = Number(headers.get("retry-after"));
  return new MytrendApiError(status, e.code || "UNKNOWN", e.message || `Request failed (${status})`, e.category === "photo" ? "photo" : "service", headers.get("x-request-id"), Number.isFinite(ra) && ra > 0 ? Math.min(ra, 300) : null);
}

export class MytrendClient {
  baseUrl: string;
  private opts: ClientOptions;

  /** `new MytrendClient({ baseUrl, getToken })`. The older form `new MytrendClient(baseUrl, getToken)` still works. */
  constructor(a: string | ClientOptions, getToken?: () => string | Promise<string>) {
    const o: ClientOptions = typeof a === "string" ? { baseUrl: a, getToken: getToken as () => string | Promise<string> } : a;
    if (!o.baseUrl || typeof o.getToken !== "function") throw new Error("MytrendClient needs baseUrl and getToken");
    this.opts = o;
    this.baseUrl = o.baseUrl.replace(/\/+$/, "");
  }

  private async send(path: string, init: RequestInit, token: string): Promise<{ status: number; body: any; headers: Headers }> {
    const f = this.opts.fetchImpl ?? fetch;
    let res: Response;
    try {
      res = await f(this.baseUrl + path, { ...init, headers: { Authorization: `Bearer ${token}`, ...((init.headers as Record<string, string>) || {}) } });
    } catch (e) {
      if ((e as Error)?.name === "AbortError") throw new MytrendApiError(0, "CANCELLED", "Cancelled.", "service", null);
      throw new MytrendApiError(0, "NETWORK", "We couldn't reach the server. Check your connection and try again.", "service", null);
    }
    const body = await res.json().catch(() => ({}));
    return { status: res.status, body, headers: res.headers };
  }

  /** One authenticated request with the 401 -> refresh token -> retry-once rule. */
  private async request(path: string, init: RequestInit = {}): Promise<{ status: number; body: any }> {
    let r = await this.send(path, init, await this.opts.getToken());
    if (r.status === 401 && this.opts.refreshToken) r = await this.send(path, init, await this.opts.refreshToken());
    if (r.status >= 400) throw toError(r.status, r.body, r.headers);
    return r;
  }

  // ------------------------------------------------------------------ templates
  async listTemplates(): Promise<Template[]> {
    return (await this.request("/v1/templates")).body.templates;
  }
  async getTemplate(id: string): Promise<Template> {
    return (await this.request(`/v1/templates/${encodeURIComponent(id)}`)).body;
  }

  /** The capture slots to show for a template, in the order the API expects: slot 0 is `photo`, slot 1 is `photo_2`. Use the label as the on-screen caption of each slot. */
  slotsFor(t: Template): { field: "photo" | "photo_2"; label: string }[] {
    if (t.faces === 1) return [{ field: "photo", label: "Your photo" }];
    const [a, b] = t.slot_labels ?? ["Person 1", "Person 2"];
    return [{ field: "photo", label: a }, { field: "photo_2", label: b }];
  }

  // ------------------------------------------------------------------ jobs
  /**
   * Starts a video. Do NOT set a Content-Type header yourself: the browser adds the multipart boundary.
   * React Native: pass `{ uri, name, type }` objects (cast to Blob) instead of Blobs.
   * With `onUploadProgress` the upload goes through XMLHttpRequest so you can draw a progress bar; the bar reaches 100% when the bytes are SENT, after that show
   * "Checking your photo..." until the answer arrives (validation and storage take a moment).
   */
  async createJob(input: CreateJobInput): Promise<{ job: Job; created: boolean; reusedExisting: boolean }> {
    const build = () => {
      const fd = new FormData();
      fd.append("template_id", input.templateId);
      fd.append("age_confirmed", input.ageConfirmed === true ? "true" : "false");     // must be exactly "true"
      fd.append("photo", input.photo, "photo.jpg");
      if (input.rightsConfirmed === true) fd.append("rights_confirmed", "true");
      if (input.photo2) {
        if (input.rightsConfirmed2 === true) fd.append("rights_confirmed_2", "true");
        fd.append("age_confirmed_2", input.ageConfirmed2 === true ? "true" : "false");
        fd.append("photo_2", input.photo2, "photo2.jpg");
      }
      return fd;
    };
    const once = async (token: string) => {
      if (input.onUploadProgress) return this.uploadXhr(build(), token, input.onUploadProgress, input.signal);
      return this.send("/v1/jobs", { method: "POST", body: build(), signal: input.signal }, token);
    };
    let r = await once(await this.opts.getToken());
    if (r.status === 401 && this.opts.refreshToken) r = await once(await this.opts.refreshToken());   // a 401 means nothing was processed: safe to send again
    if (r.status >= 400) throw toError(r.status, r.body, r.headers);
    return { job: r.body.job, created: r.body.created, reusedExisting: r.status === 200 };
  }

  private uploadXhr(fd: FormData, token: string, onProgress: (p: UploadProgress) => void, signal?: AbortSignal): Promise<{ status: number; body: any; headers: Headers }> {
    return new Promise((resolve, reject) => {
      const xhr = (this.opts.xhrFactory ?? (() => new XMLHttpRequest()))();
      xhr.open("POST", this.baseUrl + "/v1/jobs");
      xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress({ loaded: e.loaded, total: e.total, fraction: e.total ? e.loaded / e.total : 0 }); };
      xhr.onload = () => {
        let body: any = {};
        try { body = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
        const rid = xhr.getResponseHeader("x-request-id"), retryAfter = xhr.getResponseHeader("retry-after");
        resolve({ status: xhr.status, body, headers: { get: (n: string) => (n.toLowerCase() === "x-request-id" ? rid : n.toLowerCase() === "retry-after" ? retryAfter : null) } as unknown as Headers });
      };
      xhr.onerror = () => reject(new MytrendApiError(0, "NETWORK", "We couldn't reach the server. Check your connection and try again.", "service", null));
      xhr.onabort = () => reject(new MytrendApiError(0, "CANCELLED", "Cancelled.", "service", null));
      if (signal) { if (signal.aborted) return xhr.abort(); signal.addEventListener("abort", () => xhr.abort(), { once: true }); }
      xhr.send(fd);
    });
  }

  async getJob(jobId: string): Promise<Job> {
    return (await this.request(`/v1/jobs/${encodeURIComponent(jobId)}`)).body;
  }

  /**
   * Polls until the job is completed or failed and returns it. Every 2 s for the first minute, then every 5 s. A few transient errors in a row (network drop, 503) are tolerated;
   * a 401 or 404 stops at once. Use `signal` to stop when the screen closes. Tip: also refresh when the tab becomes visible again.
   */
  async waitForJob(jobId: string, o: WaitOptions = {}): Promise<Job> {
    const started = Date.now();
    const fast = o.pollMs ?? 2000, slow = o.slowPollMs ?? 5000, after = o.slowAfterMs ?? 60000, maxBad = o.maxTransientErrors ?? 5;
    let bad = 0;
    for (;;) {
      try {
        const job = await this.getJob(jobId);
        bad = 0;
        o.onUpdate?.(job);
        if (job.state === "completed" || job.state === "failed") return job;
      } catch (e) {
        const err = e as MytrendApiError;
        if (err.code === "RATE_LIMITED") { await sleep(Math.max(fast, (err.retryAfterSeconds ?? 5) * 1000), o.signal); continue; }      // the server said exactly when to come back: not a failure
        const transient = err.code === "NETWORK" || err.status === 503 || err.status === 500;
        if (!transient || ++bad > maxBad) throw err;
      }
      await sleep(Date.now() - started > after ? slow : fast, o.signal);
    }
  }

  async getVideoLink(jobId: string): Promise<VideoLink> {
    return (await this.request(`/v1/jobs/${encodeURIComponent(jobId)}/video`)).body;     // temporary: ask again instead of storing it
  }

  /**
   * Deletes the finished video AND removes the job from "My videos". Resolves with nothing on success (HTTP 204). Errors: 404 NOT_FOUND (not your job, or already deleted: treat as gone),
   * 409 JOB_NOT_COMPLETED (still being created: wait), 503 SERVICE_UNAVAILABLE (NOT deleted for sure: tell the user to try again; repeating is safe), 401 UNAUTHENTICATED.
   * Only a resolved promise means it is deleted. Remove the job from your list when it resolves (or on 404).
   */
  async deleteJob(jobId: string): Promise<void> {
    await this.request(`/v1/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
  }

  /**
   * Deletes ONLY the video file. The job stays in "My videos" as completed, and getVideoLink() then fails with VIDEO_UNAVAILABLE (410, the "expired" state), exactly as after the retention period.
   * Idempotent: deleting a video that is already gone resolves again. Same errors as deleteJob; a failed job has no video (409).
   */
  async deleteJobVideo(jobId: string): Promise<void> {
    await this.request(`/v1/jobs/${encodeURIComponent(jobId)}/video`, { method: "DELETE" });
  }

  /**
   * Deletes ALL the user's finished videos and history entries (the sign-in account itself is not touched). The API deletes at most 100 per call; this repeats until none remain and resolves with the total.
   * Errors: 409 JOB_NOT_COMPLETED when a video is still being created (NOTHING is deleted: wait and retry), 503 SERVICE_UNAVAILABLE (some may already be deleted; repeating is safe), 401.
   */
  async deleteAllJobs(): Promise<{ deleted: number }> {
    let deleted = 0;
    for (let i = 0; i < 100; i++) {
      const b = (await this.request("/v1/jobs", { method: "DELETE" })).body as { deleted: number; remaining: boolean };
      deleted += b.deleted;
      if (!b.remaining || b.deleted === 0) return { deleted };
    }
    return { deleted };
  }

  async listJobs(o: { limit?: number; cursor?: string | null } = {}): Promise<JobPage> {
    const q = new URLSearchParams({ limit: String(o.limit ?? 20) });
    if (o.cursor) q.set("cursor", o.cursor);
    return (await this.request(`/v1/jobs?${q}`)).body;
  }

  /** All pages of "My videos", newest first: `for await (const job of client.listAllJobs()) ...` */
  async *listAllJobs(pageSize = 20): AsyncGenerator<Job> {
    let cursor: string | null = null;
    do {
      const page: JobPage = await this.listJobs({ limit: pageSize, cursor });
      for (const j of page.jobs) yield j;
      cursor = page.next_cursor;
    } while (cursor);
  }
}

/** What to tell the user and what to offer, from any error. The `message` is always safe to show as it is. */
export function describeError(e: unknown): { message: string; action: "retake_photo" | "confirm_age" | "confirm_consent" | "sign_in" | "retry_later" | "wait" | "choose_template" | "expired" | "contact_support"; requestId: string | null } {
  if (!(e instanceof MytrendApiError)) return { message: "Something went wrong. Please try again.", action: "retry_later", requestId: null };
  const base = { message: e.message, requestId: e.requestId };
  switch (e.code) {
    case "AGE_NOT_CONFIRMED": return { ...base, action: "confirm_age" };
    case "CONSENT_NOT_CONFIRMED": return { ...base, action: "confirm_consent" };       // the photos stay: the user only has to tick the statements
    case "UNKNOWN_TEMPLATE": return { ...base, action: "choose_template" };
    case "TOO_MANY_JOBS": case "RATE_LIMITED": return { ...base, action: "wait" };
    case "UNAUTHENTICATED": return { ...base, action: "sign_in" };
    case "VIDEO_UNAVAILABLE": return { ...base, action: "expired" };
    case "NETWORK": case "SERVICE_UNAVAILABLE": case "STORAGE_ERROR": return { ...base, action: "retry_later" };
    case "INTERNAL": return { ...base, action: "contact_support" };
    default: return { ...base, action: e.category === "photo" ? "retake_photo" : "retry_later" };
  }
}
