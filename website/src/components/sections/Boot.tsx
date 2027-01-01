import { useEffect, useMemo, useState } from "react";
import { mulberry32 } from "@/lib/motion";
import { WORDMARK_COLS, WORDMARK_ROWS, wordmarkCells } from "@/lib/wordmark";

const KEY = "unsql-booted";

function shouldBoot() {
  if (window.location.pathname !== "/" || window.location.hash) return false;
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return false;
  try {
    return window.localStorage.getItem(KEY) !== "1";
  } catch {
    return false;
  }
}

const LINES = [
  { t: 1200, text: "connecting…" },
  { t: 1320, text: "policy loaded" },
  { t: 1440, text: "session ready" },
];

/** First visit only. Hard limit 1.6s. Any input skips it. The page loads underneath. */
export function Boot() {
  const [run, setRun] = useState(() => shouldBoot());
  const [n, setN] = useState(0);
  const cells = useMemo(() => {
    const r = mulberry32(3);
    return wordmarkCells().map((c) => ({ ...c, dx: (r() * 2 - 1) * 24, dy: (r() * 2 - 1) * 14, d: Math.round(r() * 400) }));
  }, []);

  useEffect(() => {
    if (!run) return;
    try {
      window.localStorage.setItem(KEY, "1");
    } catch {
      /* storage unavailable */
    }
    const timers = LINES.map((l, i) => window.setTimeout(() => setN(i + 1), l.t));
    const end = window.setTimeout(() => setRun(false), 1600);
    const skip = () => setRun(false);
    const evs = ["keydown", "pointerdown", "wheel", "touchstart"] as const;
    evs.forEach((e) => window.addEventListener(e, skip, { passive: true }));
    return () => {
      timers.forEach(clearTimeout);
      clearTimeout(end);
      evs.forEach((e) => window.removeEventListener(e, skip));
    };
  }, [run]);

  if (!run) return null;
  return (
    <div className="fixed inset-0 z-[90] flex flex-col items-start justify-center bg-bg px-[clamp(20px,5vw,64px)]" role="status" aria-label="Starting UNSQL. Press any key to skip.">
      <svg viewBox={`0 0 ${WORDMARK_COLS} ${WORDMARK_ROWS}`} className="w-full max-w-[720px] text-blue" fill="currentColor" shapeRendering="crispEdges" aria-hidden="true">
        {cells.map((c) => (
          <rect
            key={`${c.x}-${c.y}`}
            x={c.x + 0.03}
            y={c.y + 0.03}
            width={0.94}
            height={0.94}
            style={{ ["--dx" as string]: c.dx, ["--dy" as string]: c.dy, animationDelay: `${c.d}ms` }}
            className="boot-cell"
          />
        ))}
      </svg>
      <ul className="m-0 mt-8 min-h-[5.5em] list-none p-0 text-[0.875rem] text-soft" aria-hidden="true">
        {LINES.slice(0, n).map((l) => (
          <li key={l.text}>
            <span className="text-mint">&gt;</span> {l.text}
          </li>
        ))}
      </ul>
      <p className="m-0 text-[0.75rem] text-muted" aria-hidden="true">
        Press any key to skip
      </p>
    </div>
  );
}
