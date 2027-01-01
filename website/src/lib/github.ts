import { release } from "@/config/release";
import type { LatestRelease } from "./releaseView";

export interface RepoData {
  stars?: number;
  openIssues?: number;
  pushedAt?: string;
  commit?: string;
  release?: LatestRelease | null;
}

const OWNER_REPO = release.repoUrl.replace("https://github.com/", "");
const API = `https://api.github.com/repos/${OWNER_REPO}`;

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null;
const isCount = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0;
const isIso = (v: unknown): v is string => typeof v === "string" && !Number.isNaN(Date.parse(v));

export function parseRepo(j: unknown): Pick<RepoData, "stars" | "openIssues" | "pushedAt"> {
  if (!isObj(j)) return {};
  const out: Pick<RepoData, "stars" | "openIssues" | "pushedAt"> = {};
  if (isCount(j.stargazers_count)) out.stars = j.stargazers_count;
  if (isCount(j.open_issues_count)) out.openIssues = j.open_issues_count;
  if (isIso(j.pushed_at)) out.pushedAt = j.pushed_at;
  return out;
}

/** First line only, trimmed. React escapes it on render; we never inject HTML. */
export function parseCommit(j: unknown): string | undefined {
  if (!Array.isArray(j) || !isObj(j[0])) return undefined;
  const c = j[0].commit;
  if (!isObj(c) || typeof c.message !== "string") return undefined;
  const line = c.message.split("\n")[0].trim();
  return line ? line.slice(0, 140) : undefined;
}

export function parseRelease(j: unknown): LatestRelease | undefined {
  if (!isObj(j) || typeof j.tag_name !== "string" || !isIso(j.published_at)) return undefined;
  const url = typeof j.html_url === "string" && j.html_url.startsWith("https://github.com/") ? j.html_url : `${release.repoUrl}/releases`;
  const assets = Array.isArray(j.assets)
    ? j.assets.flatMap((a) =>
        isObj(a) && typeof a.name === "string" && typeof a.browser_download_url === "string" && a.browser_download_url.startsWith("https://") && isCount(a.size)
          ? [{ name: a.name.slice(0, 120), url: a.browser_download_url, size: a.size }]
          : [],
      )
    : [];
  return { tag: j.tag_name.slice(0, 60), date: j.published_at, url, assets };
}

type Fetcher = (url: string, init?: RequestInit) => Promise<Response>;

async function getJson(f: Fetcher, url: string): Promise<{ ok: boolean; status: number; json?: unknown }> {
  try {
    const r = await f(url, { headers: { Accept: "application/vnd.github+json" } });
    if (!r.ok) return { ok: false, status: r.status };
    return { ok: true, status: r.status, json: await r.json() };
  } catch {
    return { ok: false, status: 0 };
  }
}

/** Never throws. Anything that fails or has the wrong shape is simply left out. */
export async function fetchRepoData(f: Fetcher = fetch): Promise<RepoData> {
  const [repo, commits, rel] = await Promise.all([
    getJson(f, API),
    getJson(f, `${API}/commits?per_page=1`),
    getJson(f, `${API}/releases/latest`),
  ]);
  const data: RepoData = {};
  if (repo.ok) Object.assign(data, parseRepo(repo.json));
  if (commits.ok) {
    const c = parseCommit(commits.json);
    if (c) data.commit = c;
  }
  if (rel.ok) {
    const r = parseRelease(rel.json);
    if (r) data.release = r;
  } else if (rel.status === 404) {
    data.release = null;
  }
  return data;
}

export function relativeTime(iso: string, now = Date.now()): string {
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  const units: [number, string][] = [
    [31536000, "year"],
    [2592000, "month"],
    [86400, "day"],
    [3600, "hour"],
    [60, "minute"],
  ];
  for (const [n, name] of units) {
    if (s >= n) {
      const v = Math.floor(s / n);
      return `${v} ${name}${v === 1 ? "" : "s"} ago`;
    }
  }
  return "just now";
}

const KEY = "unsql-repo-v1";
export function readCache(): RepoData | undefined {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return undefined;
    const { t, d } = JSON.parse(raw) as { t: number; d: RepoData };
    return Date.now() - t < 3600_000 ? d : undefined;
  } catch {
    return undefined;
  }
}
export function writeCache(d: RepoData) {
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ t: Date.now(), d }));
  } catch {
    /* storage unavailable */
  }
}
