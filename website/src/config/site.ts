import { release } from "./release";

export const site = {
  name: "UNSQL",
  title: "UNSQL: talk to your database, keep the last word",
  description:
    "A terminal-first natural-language workspace for relational databases. A model proposes SQL. Deterministic code checks, executes, verifies and records it.",
  repoUrl: release.repoUrl,
  version: release.version,
  license: "MIT",
  licenseUrl: `${release.repoUrl}/blob/main/LICENSE`,
  /** Set VITE_SITE_URL at build time to enable canonical URLs. */
  url: (import.meta.env.VITE_SITE_URL as string | undefined)?.replace(/\/$/, "") ?? "",
  screenshotsNote: "Screenshots were captured on Oracle 23 with nvidia/nemotron-3.5-lightning-30b-a3b.",
  replayLabel: "Recorded from a real session, replayed here. No database is connected.",
} as const;

export const NAV = [
  { label: "Ask", to: "/#ask", id: "ask" },
  { label: "Plan and Build", to: "/#the-gate", id: "plan-and-build" },
  { label: "Docs", to: "/docs" },
  { label: "Safety", to: "/safety" },
  { label: "Install", to: "/install" },
] as const;
