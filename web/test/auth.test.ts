import { createServer, type Server } from "node:http";
import { exportJWK, generateKeyPair, SignJWT } from "jose";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { bearerToken, createVerifier } from "../lib/auth";
import { ApiError } from "../lib/errors";
import { AUDIENCE, ISSUER, TEST_SECRET, mint } from "./helpers";

const verify = createVerifier({ issuer: ISSUER, audience: AUDIENCE, secret: TEST_SECRET });
const rejects = async (token: string) => { try { await verify(token); return null; } catch (e) { return e instanceof ApiError ? e.code : "other"; } };
const UUID = "5b2c1f9e-3c4d-4a6b-8e7f-0a1b2c3d4e5f";

describe("JWT verification (HS256, Supabase style)", () => {
  it("accepts a valid token and returns the subject as the user id", async () => expect(await verify(await mint(UUID))).toEqual({ userId: UUID }));
  it("rejects a token signed with another secret", async () => expect(await rejects(await mint(UUID, {}, { secret: "another-secret-another-secret-another-secret!!" }))).toBe("UNAUTHENTICATED"));
  it("rejects an expired token", async () => expect(await rejects(await mint(UUID, {}, { exp: Math.floor(Date.now() / 1000) - 3600 }))).toBe("UNAUTHENTICATED"));
  it("rejects the wrong issuer and the wrong audience", async () => {
    expect(await rejects(await mint(UUID, {}, { iss: "https://evil.invalid/auth/v1" }))).toBe("UNAUTHENTICATED");
    expect(await rejects(await mint(UUID, {}, { aud: "something-else" }))).toBe("UNAUTHENTICATED");
  });
  it("rejects a different algorithm (HS512) even with the right secret", async () => expect(await rejects(await mint(UUID, {}, { alg: "HS512" }))).toBe("UNAUTHENTICATED"));
  it("rejects an unsigned token (alg none)", async () => {
    const b = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
    const t = `${b({ alg: "none", typ: "JWT" })}.${b({ sub: UUID, iss: ISSUER, aud: AUDIENCE, role: "authenticated", exp: Math.floor(Date.now() / 1000) + 3600 })}.`;
    expect(await rejects(t)).toBe("UNAUTHENTICATED");
  });
  it("rejects garbage and a tampered payload", async () => {
    expect(await rejects("not-a-token")).toBe("UNAUTHENTICATED");
    const parts = (await mint(UUID)).split(".");
    const forged = Buffer.from(JSON.stringify({ sub: "someone-else", iss: ISSUER, aud: AUDIENCE, role: "authenticated", exp: Math.floor(Date.now() / 1000) + 3600 })).toString("base64url");
    expect(await rejects(`${parts[0]}.${forged}.${parts[2]}`)).toBe("UNAUTHENTICATED");
  });
  it("rejects a token without a subject, or with a subject the worker would not accept", async () => {
    expect(await rejects(await mint(null))).toBe("UNAUTHENTICATED");
    for (const bad of ["has space", "semi;colon", "../x", "a".repeat(65), ""]) expect(await rejects(await mint(bad)), bad).toBe("UNAUTHENTICATED");
  });
  it("rejects non-user roles (the anon key) and anonymous sign-ins unless allowed", async () => {
    expect(await rejects(await mint(UUID, { role: "anon" }))).toBe("UNAUTHENTICATED");
    expect(await rejects(await mint(UUID, { is_anonymous: true }))).toBe("UNAUTHENTICATED");
    const lax = createVerifier({ issuer: ISSUER, audience: AUDIENCE, secret: TEST_SECRET, allowAnonymous: true });
    expect(await lax(await mint(UUID, { is_anonymous: true }))).toEqual({ userId: UUID });
  });
  it("never explains why a token was refused", async () => {
    try { await verify(await mint(UUID, {}, { secret: "another-secret-another-secret-another-secret!!" })); } catch (e) { expect((e as ApiError).publicMessage).toBe("Please sign in again."); }
  });
});

describe("configuration fails closed", () => {
  it("refuses an incomplete or ambiguous setup", () => {
    expect(() => createVerifier({ issuer: "", audience: AUDIENCE, secret: TEST_SECRET })).toThrow();
    expect(() => createVerifier({ issuer: ISSUER, audience: AUDIENCE })).toThrow(/exactly one/);
    expect(() => createVerifier({ issuer: ISSUER, audience: AUDIENCE, secret: TEST_SECRET, jwksUrl: "https://x.invalid/jwks" })).toThrow(/exactly one/);
    expect(() => createVerifier({ issuer: ISSUER, audience: AUDIENCE, secret: "short" })).toThrow(/too short/);
  });
});

describe("bearer header parsing", () => {
  const req = (h?: string) => new Request("http://x/", { headers: h ? { authorization: h } : {} });
  it("extracts the token", () => expect(bearerToken(req("Bearer abc.def-ghi_jkl"))).toBe("abc.def-ghi_jkl"));
  it("refuses a missing, Basic, empty or malformed header", () => {
    for (const h of [undefined, "Basic abc", "Bearer ", "Bearer", "Bearer a b", "Bearer a;b", "Token abc", "abc"]) expect(() => bearerToken(req(h)), String(h)).toThrow(ApiError);
  });
  it("accepts the scheme in any letter case (RFC 7235), as many HTTP libraries send it lowercase", () => {
    for (const s of ["Bearer", "bearer", "BEARER", "bEaReR"]) expect(bearerToken(req(`${s} abc.def`))).toBe("abc.def");
  });
});

describe("JWKS (asymmetric keys, fetched over HTTP from a local test server)", () => {
  let server: Server; let url = ""; let priv: CryptoKey; let other: CryptoKey;
  beforeAll(async () => {
    const a = await generateKeyPair("RS256", { extractable: true }); const b = await generateKeyPair("RS256");
    priv = a.privateKey; other = b.privateKey;
    const jwk = { ...(await exportJWK(a.publicKey)), kid: "k1", alg: "RS256", use: "sig" };
    server = createServer((_, res) => { res.setHeader("content-type", "application/json"); res.end(JSON.stringify({ keys: [jwk] })); });
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    url = `http://127.0.0.1:${(server.address() as { port: number }).port}/jwks.json`;
  });
  afterAll(() => { server.close(); });
  const sign = (key: CryptoKey, o: { aud?: string } = {}) => new SignJWT({ role: "authenticated" }).setProtectedHeader({ alg: "RS256", kid: "k1" }).setSubject(UUID).setIssuer(ISSUER).setAudience(o.aud ?? AUDIENCE).setExpirationTime("1h").sign(key);
  it("accepts a token signed by the published key, refuses another key, and refuses an HS256 token (algorithm confusion)", async () => {
    const v = createVerifier({ issuer: ISSUER, audience: AUDIENCE, jwksUrl: url });
    expect(await v(await sign(priv))).toEqual({ userId: UUID });
    await expect(v(await sign(other))).rejects.toMatchObject({ code: "UNAUTHENTICATED" });
    await expect(v(await sign(priv, { aud: "wrong" }))).rejects.toMatchObject({ code: "UNAUTHENTICATED" });
    await expect(v(await mint(UUID))).rejects.toMatchObject({ code: "UNAUTHENTICATED" });
  });
});
