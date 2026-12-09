import { describe, expect, it } from "vitest";
import { s3RegionFromEnv } from "../lib/runtime";

describe("S3 region (DigitalOcean Spaces)", () => {
  it("is taken from a Spaces endpoint, overridable, and auto elsewhere", () => {
    expect(s3RegionFromEnv({ S3_ENDPOINT: "https://nyc3.digitaloceanspaces.com" })).toBe("nyc3");
    expect(s3RegionFromEnv({ S3_ENDPOINT: "https://fra1.digitaloceanspaces.com", S3_REGION: "custom" })).toBe("custom");
    expect(s3RegionFromEnv({ S3_ENDPOINT: "https://abc.r2.cloudflarestorage.com" })).toBe("auto");
    expect(s3RegionFromEnv({ S3_ENDPOINT: "http://localhost:9000" })).toBe("auto");
    expect(s3RegionFromEnv({})).toBe("auto");
  });
});
