import { describe, expect, it } from "vitest";
import { fetchStars, formatStars } from "../../src/lib/stars";

describe("stars", () => {
  it("formats compactly", () => {
    expect([1, 999, 1000, 26_480].map(formatStars)).toEqual(["1", "999", "1k", "26.5k"]);
  });
  it("returns nothing on failure instead of a made-up number", async () => {
    expect(await fetchStars((async () => new Response("", { status: 403 })) as typeof fetch)).toBeUndefined();
    expect(await fetchStars((async () => Promise.reject(new Error("offline"))) as typeof fetch)).toBeUndefined();
  });
});
