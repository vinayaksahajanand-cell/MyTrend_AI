// The API has no home page: the bare address opens the public API docs (Swagger UI) instead of a 404. The docs follow API_DOCS (off = this is a plain 404 too).
// A RELATIVE redirect, so it works behind a proxy or tunnel (the request URL the server sees can be an internal one).
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export function GET(): Response {
  return new Response(null, { status: 307, headers: { Location: "/v1/docs" } });
}
