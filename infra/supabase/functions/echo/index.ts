// VERIFICATION-ONLY stand-in for RunPod's `POST <base>/<endpoint>/run`. Not part of the product. Used by docs/SUPABASE_VERIFICATION_RUNBOOK.md (steps V4 to V9).
// It lives in YOUR OWN Supabase project, so the checks never contact RunPod or any third party.
//
// Deploy with "Verify JWT" / "Enforce JWT verification" turned OFF for this function: the sender authenticates with the dummy key below, not with a Supabase JWT,
// and Supabase's gateway would otherwise answer 401 before this code runs. Set the function secret ECHO_EXPECTED_KEY to the SAME dummy key you store in Vault as 'runpod_api_key'.
// Answers: 200 {"id": "echo-<uuid>", "status": "IN_QUEUE"} for a good request; 401 when the Authorization header is not "Bearer <ECHO_EXPECTED_KEY>"
// (this is how step V5 produces a real client-error answer: store a wrong key in Vault); 400 for a body that is not exactly {"input": {"job_id": "<24 hex>"}}; 404 for any other path/method.
// Logs only the outcome and the job id: never the key, never the header. Written from memory of the Deno / Supabase Edge Functions API (UNVERIFIED): if it does not deploy, fix it in the dashboard editor.

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

Deno.serve(async (req: Request) => {
  const url = new URL(req.url);
  if (req.method !== "POST" || !url.pathname.endsWith("/run")) {
    console.log("echo: 404");
    return json(404, { error: "not found" });
  }
  const expected = Deno.env.get("ECHO_EXPECTED_KEY") ?? "";
  const auth = req.headers.get("authorization") ?? "";
  if (expected === "" || auth !== `Bearer ${expected}`) {
    console.log("echo: 401");
    return json(401, { error: "unauthorized" });
  }
  let body: { input?: Record<string, unknown> } | null = null;
  try {
    body = await req.json();
  } catch (_e) {
    body = null;
  }
  const input = body && typeof body === "object" ? body.input : undefined;
  const jobId = input && typeof input === "object" ? input["job_id"] : undefined;
  if (typeof jobId !== "string" || !/^[0-9a-f]{24}$/.test(jobId) || Object.keys(input as object).length !== 1) {
    console.log("echo: 400");
    return json(400, { error: "bad request" });
  }
  console.log(`echo: 200 job ${jobId}`);
  return json(200, { id: `echo-${crypto.randomUUID()}`, status: "IN_QUEUE" });
});
