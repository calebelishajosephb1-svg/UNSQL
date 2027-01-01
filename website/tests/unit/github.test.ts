import { describe, expect, it } from "vitest";
import { fetchRepoData, parseCommit, parseRelease, parseRepo, relativeTime } from "@/lib/github";

const ok = (j: unknown) => Promise.resolve(new Response(JSON.stringify(j), { status: 200 }));
const fail = (s: number) => Promise.resolve(new Response("{}", { status: s }));

describe("github data", () => {
  it("parses valid shapes", () => {
    expect(parseRepo({ stargazers_count: 5, open_issues_count: 2, pushed_at: "2026-01-01T00:00:00Z" })).toEqual({
      stars: 5,
      openIssues: 2,
      pushedAt: "2026-01-01T00:00:00Z",
    });
    expect(parseCommit([{ commit: { message: "Fix thing\n\nbody" } }])).toBe("Fix thing");
  });
  it("drops invalid values instead of showing zero", () => {
    expect(parseRepo({ stargazers_count: "5", open_issues_count: -1, pushed_at: "nope" })).toEqual({});
    expect(parseRepo(null)).toEqual({});
    expect(parseCommit([])).toBeUndefined();
    expect(parseRelease({ tag_name: 3 })).toBeUndefined();
  });
  it("hides everything when every request fails", async () => {
    const d = await fetchRepoData(() => Promise.reject(new Error("offline")));
    expect(d).toEqual({});
  });
  it("hides only the failed item", async () => {
    const d = await fetchRepoData((url) =>
      url.endsWith("/releases/latest")
        ? fail(404)
        : url.includes("/commits")
          ? fail(500)
          : ok({ stargazers_count: 3, open_issues_count: 0, pushed_at: "2026-01-01T00:00:00Z" }),
    );
    expect(d.stars).toBe(3);
    expect(d.openIssues).toBe(0);
    expect(d.commit).toBeUndefined();
    expect(d.release).toBeNull();
  });
  it("does not treat a rate limit as no release", async () => {
    const d = await fetchRepoData(() => fail(403));
    expect(d.release).toBeUndefined();
  });
  it("computes relative time", () => {
    const now = Date.parse("2026-01-10T00:00:00Z");
    expect(relativeTime("2026-01-07T00:00:00Z", now)).toBe("3 days ago");
    expect(relativeTime("2026-01-09T23:00:00Z", now)).toBe("1 hour ago");
  });
});
