import { release } from "@/config/release";
import { parseRepo } from "./github";

const API = `https://api.github.com/repos/${release.repoUrl.replace("https://github.com/", "")}`;

export async function fetchStars(f: typeof fetch = fetch): Promise<number | undefined> {
  try {
    const r = await f(API, { headers: { Accept: "application/vnd.github+json" } });
    return r.ok ? parseRepo(await r.json()).stars : undefined;
  } catch {
    return undefined;
  }
}

/** 1, 999, 1k, 26.5k */
export const formatStars = (n: number) =>
  new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n).toLowerCase();
