import { useEffect, useMemo, useRef } from "react";
import { copy } from "@/content/copy";
import { useReducedMotion } from "@/lib/hooks";
import { clamp } from "@/lib/motion";
import { trackProgress } from "@/lib/scroll";
import { progress, useSite } from "@/lib/store";

/** Pinned briefly. Words light from muted to white with scroll. A blue line draws between the sentences. */
export function Stance() {
  const tier = useSite((s) => s.tier);
  const reduced = useReducedMotion();
  const animate = tier !== "C" && !reduced;
  const outer = useRef<HTMLElement>(null);
  const line = useRef<HTMLDivElement>(null);
  const words = useMemo(
    () => [
      ...copy.stance.one.split(" ").map((w) => ({ w, s: 0 })),
      ...copy.stance.two.split(" ").map((w) => ({ w, s: 1 })),
    ],
    [],
  );
  const refs = useRef<(HTMLSpanElement | null)[]>([]);

  useEffect(() => {
    const el = outer.current;
    if (!el || !animate) return;
    const n1 = copy.stance.one.split(" ").length;
    const n2 = words.length - n1;
    const paint = (p: number) => {
      words.forEach((wd, i) => {
        let t: number;
        if (wd.s === 0) t = clamp((p - 0.05 - (i / n1) * 0.2) / 0.08);
        else t = clamp((p - 0.62 - ((i - n1) / n2) * 0.28) / 0.08);
        const node = refs.current[i];
        if (node) node.style.color = `color-mix(in srgb, var(--color-ink) ${Math.round(t * 100)}%, var(--color-muted))`;
      });
      if (line.current) line.current.style.transform = `scaleX(${clamp((p - 0.38) / 0.24)})`;
    };
    return trackProgress(el, progress.stance, paint);
  }, [animate, words]);

  return (
    <section
      id="stance"
      data-section="stance"
      ref={outer}
      aria-label="Our position"
      className="relative"
      style={animate ? { height: "260svh" } : undefined}
    >
      <div className={animate ? "stage flex items-center" : "py-28"}>
        <div className="wrap relative w-full">
          <p className="display m-0">
            {words
              .filter((w) => w.s === 0)
              .map((w, i) => (
                <span key={i} className="stance-word" style={animate ? undefined : { color: "var(--color-ink)" }} ref={(n) => { refs.current[i] = n; }}>
                  {w.w}{" "}
                </span>
              ))}
          </p>
          <div className="my-8 h-px w-full bg-transparent md:my-12" aria-hidden="true">
            <div ref={line} className="h-px w-full origin-left bg-blue" style={animate ? { transform: "scaleX(0)" } : undefined} />
          </div>
          <p className="display m-0">
            {words
              .map((w, i) => ({ ...w, i }))
              .filter((w) => w.s === 1)
              .map((w) => (
                <span key={w.i} className="stance-word" style={animate ? undefined : { color: "var(--color-ink)" }} ref={(n) => { refs.current[w.i] = n; }}>
                  {w.w}{" "}
                </span>
              ))}
          </p>
        </div>
      </div>
    </section>
  );
}
