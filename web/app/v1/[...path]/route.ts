import { ApiError } from "../../../lib/errors";
import { preflight, route } from "../../../lib/http";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// Every unknown /v1 path answers the same JSON envelope as the rest of the API (never an HTML page).
const notFound = route(async () => { throw new ApiError("NOT_FOUND", "no such route", 404, "No such route."); }, { auth: false });
export const GET = notFound;
export const POST = notFound;
export const PUT = notFound;
export const PATCH = notFound;
export const DELETE = notFound;
export const OPTIONS = preflight;
