import type { ReleaseConfig } from "@/config/release";

export interface LatestRelease {
  tag: string;
  date: string;
  url: string;
  assets: { name: string; url: string; size: number }[];
}

export type NpmView =
  | { status: "coming-soon"; display: string; copyEnabled: false; commands: [] }
  | {
      status: "live";
      copyEnabled: true;
      nodeNote: string;
      commands: { label: string; text: string }[];
    };

export function npmView(cfg: ReleaseConfig): NpmView {
  if (cfg.npm.status === "live") {
    if (cfg.npm.packageName.includes("<")) throw new Error("npm package name is still a placeholder");
    const n = cfg.npm.packageName;
    return {
      status: "live",
      copyEnabled: true,
      nodeNote: "Node.js 22+ is required.",
      commands: [
        { label: "Install", text: `npm install -g ${n}` },
        { label: "Run", text: "unsql" },
        { label: "One-off session", text: `npx ${n}` },
        { label: "Upgrade", text: `npm install -g ${n}@latest` },
      ],
    };
  }
  return { status: "coming-soon", display: `npm install -g ${cfg.npm.packageName}`, copyEnabled: false, commands: [] };
}

export type ReleasesView =
  | { kind: "latest"; release: LatestRelease }
  | { kind: "coming-soon"; text: string }
  | { kind: "live"; url: string }
  | { kind: "unavailable"; url: string };

/** `fetched`: a release, null when GitHub reports none, undefined when the request failed or is pending. */
export function releasesView(cfg: ReleaseConfig, fetched: LatestRelease | null | undefined): ReleasesView {
  const url = `${cfg.repoUrl}/releases`;
  if (cfg.releases.status === "coming-soon") return { kind: "coming-soon", text: "Binary releases are coming soon" };
  if (cfg.releases.status === "live") return { kind: "live", url };
  if (fetched) return { kind: "latest", release: fetched };
  if (fetched === null) return { kind: "coming-soon", text: "Binary releases are coming soon" };
  return { kind: "unavailable", url };
}

export function primaryCta(cfg: ReleaseConfig): { label: string; to: string } {
  return cfg.npm.status === "live"
    ? { label: "Install", to: "/install" }
    : { label: "Build from source", to: "/install" };
}
