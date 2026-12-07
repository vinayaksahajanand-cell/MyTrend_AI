// Error taxonomy. PORT of worker/errors.py: the codes, the fixed user-safe messages and the categories are IDENTICAL (test/parity.test.ts compares them with fixtures generated from the
// Python source, and worker/tests/test_web_parity_fixtures.py fails if the Python side changes without regenerating them). Never put paths, hosts, stack traces or internals in a message.

export type Category = "photo" | "service";

export const WORKER_CODES = [
  "BAD_IMAGE", "IMAGE_TOO_LARGE", "IMAGE_DIMENSIONS", "UNSUPPORTED_TYPE", "AGE_NOT_CONFIRMED", "UNKNOWN_TEMPLATE", "TOO_MANY_JOBS", "INVALID_REQUEST",
  "NO_FACE", "TIMEOUT", "RUNNER_FAILED", "OUTPUT_INVALID", "PROVENANCE_FAILED", "STORAGE_ERROR", "WORKER_LOST", "TEMPLATE_INVALID", "INPUT_MISSING",
  "EXPIRED", "INTERNAL", "MODEL_INVALID", "DISPATCH_FAILED", "NO_FACE_2", "SAME_PHOTO", "CONSENT_NOT_CONFIRMED",
] as const;
export type WorkerCode = (typeof WORKER_CODES)[number];

// HTTP-layer codes (not in the worker): the app can branch on them too.
export const HTTP_CODES = ["UNAUTHENTICATED", "NOT_FOUND", "JOB_NOT_COMPLETED", "VIDEO_UNAVAILABLE", "SERVICE_UNAVAILABLE", "RATE_LIMITED"] as const;
export type HttpCode = (typeof HTTP_CODES)[number];
export type Code = WorkerCode | HttpCode;

const GENERIC = "We couldn't create your video this time. Please try again in a little while.";
// code -> [user message, retryable by the system, category shown to the app]
export const WORKER_TABLE: Record<WorkerCode, [string, boolean, Category]> = {
  BAD_IMAGE: ["We couldn't read that photo. Please upload a clear JPEG or PNG photo.", false, "photo"],
  IMAGE_TOO_LARGE: ["That photo is too large. Please upload a photo of 10 MB or less.", false, "photo"],
  IMAGE_DIMENSIONS: ["That photo's size is not supported. Please use a photo between 256 and 4096 pixels on each side.", false, "photo"],
  UNSUPPORTED_TYPE: ["Only JPEG and PNG photos are supported.", false, "photo"],
  AGE_NOT_CONFIRMED: ["Please confirm that you are 18 or older and that the photo shows you.", false, "photo"],
  UNKNOWN_TEMPLATE: ["That template is not available.", false, "photo"],
  TOO_MANY_JOBS: ["You already have videos in progress. Please wait for one to finish.", false, "photo"],
  INVALID_REQUEST: ["We couldn't process that request.", false, "photo"],
  NO_FACE: ["We couldn't find a clear face in your photo. Please try a front-facing photo with good light.", false, "photo"],
  TIMEOUT: [GENERIC, true, "service"],
  RUNNER_FAILED: [GENERIC, true, "service"],
  OUTPUT_INVALID: [GENERIC, false, "service"],
  PROVENANCE_FAILED: [GENERIC, false, "service"],
  STORAGE_ERROR: [GENERIC, true, "service"],
  WORKER_LOST: [GENERIC, true, "service"],
  TEMPLATE_INVALID: [GENERIC, false, "service"],
  INPUT_MISSING: ["Your photo is no longer available. Please upload it again.", false, "photo"],
  EXPIRED: ["This request took too long and was cancelled. Please try again.", false, "service"],
  INTERNAL: [GENERIC, false, "service"],
  MODEL_INVALID: [GENERIC, false, "service"],
  NO_FACE_2: ["We couldn't find a clear face in the second photo. Please try a front-facing photo with good light.", false, "photo"],
  CONSENT_NOT_CONFIRMED: ["Please confirm that you are 18 or older and that you own this photo or have permission from the person shown.", false, "photo"],
  SAME_PHOTO: ["Please upload two different photos, one for each person.", false, "photo"],
  DISPATCH_FAILED: [GENERIC, false, "service"],
};

const HTTP_TABLE: Record<HttpCode, [string, Category]> = {
  UNAUTHENTICATED: ["Please sign in again.", "service"],
  NOT_FOUND: ["Job not found.", "service"],
  JOB_NOT_COMPLETED: ["The video is not ready yet.", "service"],
  VIDEO_UNAVAILABLE: ["This video is no longer available.", "service"],
  SERVICE_UNAVAILABLE: ["The service is temporarily unavailable. Please try again in a little while.", "service"],
  RATE_LIMITED: ["Too many requests. Please wait a moment and try again.", "service"],
};

// HTTP status per code (the contract in docs/API_HANDOFF/openapi.yaml)
export const HTTP_STATUS: Partial<Record<Code, number>> = {
  IMAGE_TOO_LARGE: 413, TOO_MANY_JOBS: 429, STORAGE_ERROR: 503, INTERNAL: 500, UNKNOWN_TEMPLATE: 404, INVALID_REQUEST: 400,
  UNAUTHENTICATED: 401, NOT_FOUND: 404, JOB_NOT_COMPLETED: 409, VIDEO_UNAVAILABLE: 410, SERVICE_UNAVAILABLE: 503, RATE_LIMITED: 429,
};

export function isWorkerCode(c: unknown): c is WorkerCode {
  return typeof c === "string" && (WORKER_CODES as readonly string[]).includes(c);
}
export function userMessage(code: Code): string {
  return isWorkerCode(code) ? WORKER_TABLE[code][0] : HTTP_TABLE[code as HttpCode][0];
}
export function categoryOf(code: Code): Category {
  return isWorkerCode(code) ? WORKER_TABLE[code][2] : HTTP_TABLE[code as HttpCode][1];
}
export function isRetryable(code: WorkerCode): boolean {
  return WORKER_TABLE[code][1];
}

/** An error that maps to one HTTP response. `detail` is for operators only and is NEVER sent to the client. */
export class ApiError extends Error {
  readonly code: Code;
  readonly status: number;
  readonly detail: string;
  readonly messageOverride?: string;
  retryAfterSeconds?: number;        // set for RATE_LIMITED: sent as the Retry-After header
  constructor(code: Code, detail = "", status?: number, messageOverride?: string) {
    super(`${code}: ${detail}`);
    this.code = code;
    this.detail = detail;
    this.status = status ?? HTTP_STATUS[code] ?? 422;
    this.messageOverride = messageOverride;
  }
  get publicMessage(): string {
    return this.messageOverride ?? userMessage(this.code);
  }
}

export function errorBody(code: Code, message?: string) {
  return { error: { code, message: message ?? userMessage(code), category: categoryOf(code) } };
}
