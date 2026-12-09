// The API base URL itself (/v1) is not an endpoint; people open it in a browser. Send them to the docs page. A relative Location keeps the public host (tunnel or domain).
export function GET(): Response { return new Response(null, { status: 307, headers: { Location: "/v1/docs" } }); }
