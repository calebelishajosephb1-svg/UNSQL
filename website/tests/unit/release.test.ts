import { describe, expect, it } from "vitest";
import { assertRelease, release, type ReleaseConfig } from "@/config/release";
import { npmView, primaryCta, releasesView } from "@/lib/releaseView";

const cfg = (npm: ReleaseConfig["npm"], releases: ReleaseConfig["releases"]): ReleaseConfig => ({
  version: "1.0.0",
  repoUrl: release.repoUrl,
  npm,
  releases,
});
const soon = cfg({ status: "coming-soon", packageName: "<NPM_PACKAGE>" }, { status: "auto" });
const live = cfg({ status: "live", packageName: "example-pkg" }, { status: "auto" });
const rel = { tag: "v1.0.0", date: "2026-01-01T00:00:00Z", url: "https://github.com/x/y/releases/tag/v1.0.0", assets: [] };

describe("npm switch", () => {
  it("ships as live with the published npm package", () => {
    expect(release.npm.status).toBe("live");
    expect(release.npm.packageName).toBe("unsql-tui");
  });
  it("coming soon: literal placeholder, disabled copy, no runnable command", () => {
    const v = npmView(soon);
    expect(v.status).toBe("coming-soon");
    if (v.status !== "coming-soon") return;
    expect(v.display).toBe("npm install -g <NPM_PACKAGE>");
    expect(v.copyEnabled).toBe(false);
    expect(v.commands).toHaveLength(0);
    expect(v.display).not.toMatch(/npx/);
    expect(v.display).not.toMatch(/npm install -g [^<\s]/);
  });
  it("live: install, run, npx and upgrade", () => {
    const v = npmView(live);
    expect(v.status).toBe("live");
    if (v.status !== "live") return;
    expect(v.commands.map((c) => c.text)).toEqual([
      "npm install -g example-pkg",
      "unsql",
      "npx example-pkg",
      "npm install -g example-pkg@latest",
    ]);
    expect(v.nodeNote).toContain("22");
  });
  it("live with a placeholder name fails", () => {
    const bad = cfg({ status: "live", packageName: "<NPM_PACKAGE>" }, { status: "auto" });
    expect(() => assertRelease(bad)).toThrow(/placeholder|<|packageName/);
    expect(() => npmView(bad)).toThrow();
    expect(() => assertRelease(soon)).not.toThrow();
  });
  it("primary button follows npm status", () => {
    expect(primaryCta(soon).label).toBe("Build from source");
    expect(primaryCta(live).label).toBe("Install");
  });
});

describe("releases switch", () => {
  it("auto with a release shows it", () => {
    expect(releasesView(soon, rel)).toEqual({ kind: "latest", release: rel });
  });
  it("auto with none says coming soon", () => {
    expect(releasesView(soon, null)).toEqual({ kind: "coming-soon", text: "Binary releases are coming soon" });
  });
  it("auto with a failed request shows no made-up state", () => {
    expect(releasesView(soon, undefined).kind).toBe("unavailable");
  });
  it("coming-soon and live override the API", () => {
    const c = cfg(soon.npm, { status: "coming-soon" });
    expect(releasesView(c, rel).kind).toBe("coming-soon");
    const l = cfg(soon.npm, { status: "live" });
    expect(releasesView(l, null).kind).toBe("live");
  });
});
