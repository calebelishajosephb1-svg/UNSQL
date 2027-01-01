/**
 * The one file that switches the npm and releases placeholders.
 * See README.md ("Switching npm and releases on").
 */
export const release = {
  version: "1.0.0",
  repoUrl: "https://github.com/calebelishajosephb1-svg/UNSQL",
  npm: { status: "live" as "coming-soon" | "live", packageName: "unsql-tui" },
  releases: { status: "auto" as "auto" | "coming-soon" | "live" },
} as const;

export type ReleaseConfig = {
  readonly version: string;
  readonly repoUrl: string;
  readonly npm: { readonly status: "coming-soon" | "live"; readonly packageName: string };
  readonly releases: { readonly status: "auto" | "coming-soon" | "live" };
};

/** Throws when the config would publish a placeholder as a real package name. */
export function assertRelease(cfg: ReleaseConfig): void {
  if (cfg.npm.status === "live" && cfg.npm.packageName.includes("<")) {
    throw new Error(
      "config/release.ts: npm.status is 'live' but packageName still contains '<'. Set the real package name.",
    );
  }
}

assertRelease(release);
