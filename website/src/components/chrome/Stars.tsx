import { useEffect, useState } from "react";
import { MarkGithubIcon, StarFillIcon } from "@primer/octicons-react";
import { release } from "@/config/release";
import { fetchStars, formatStars } from "@/lib/stars";

const REFRESH_MS = 5 * 60_000;
// Below this, a counter undersells the project, so only the icon shows.
const MIN_STARS_SHOWN = 10;

/** Live star count. Shows no number until GitHub has answered. */
export function Stars() {
  const [stars, setStars] = useState<number>();
  useEffect(() => {
    let dead = false;
    const load = async () => {
      if (document.hidden) return;
      const n = await fetchStars();
      if (!dead && n !== undefined) setStars(n);
    };
    void load();
    const timer = window.setInterval(load, REFRESH_MS);
    document.addEventListener("visibilitychange", load);
    return () => {
      dead = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", load);
    };
  }, []);
  const label = stars === undefined || stars < MIN_STARS_SHOWN ? "UNSQL on GitHub" : `UNSQL on GitHub, ${stars} ${stars === 1 ? "star" : "stars"}`;
  return (
    <a
      href={release.repoUrl}
      target="_blank"
      rel="noreferrer"
      aria-label={`${label} (opens in a new tab)`}
      className="flex min-h-[44px] min-w-[44px] justify-center items-center gap-2 px-2 text-[0.875rem] tabular-nums text-soft hover:text-ink"
    >
      <MarkGithubIcon size={18} />
      {stars === undefined || stars < MIN_STARS_SHOWN ? null : (
        <>
          <span>{formatStars(stars)}</span>
          <StarFillIcon size={14} className="text-mint" />
        </>
      )}
    </a>
  );
}
