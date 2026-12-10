import { preflight, route } from "../../../lib/http";
import { startSimple } from "../../../lib/simple_generate";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

// SIMPLE PARTNER API (partner key only). One call starts a video; the answer is a task id, and the task's status (with the finished video's link) is at GET /v1/generate/{task_id}.
//   POST /v1/generate    multipart/form-data, header  X-API-Key: mtk_...   (or Authorization: Bearer mtk_...)   The X-Mytrend-End-User header is optional here.
//     image            the photo (JPEG or PNG)                                   image_2  the second person's photo (only for a two-person template)
//     category         pick the first template of this category that fits the number of photos      OR      template_id  a specific template (not both)
//     age_confirmed=true, rights_confirmed=true   (and age_confirmed_2 / rights_confirmed_2 for a second person): the same declarations as every other job.
//   -> 202 { task_id, status, template_id, created }    (200 with created:false when the identical live task already exists)
// It is a thin layer over POST /v1/jobs: the same validation, limits, consent record and queue. Without X-Mytrend-End-User, all of that key's simple tasks belong to one end user and share its limits.
export const POST = route((ctx) => startSimple(ctx), { partnerOnly: true, defaultEndUser: "_default" });
export const OPTIONS = preflight;
