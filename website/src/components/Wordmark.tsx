import { WORDMARK_COLS, WORDMARK_ROWS, wordmarkSvgRects } from "@/lib/wordmark";

const rects = wordmarkSvgRects();

/** The same matrix as the 3D mark, rendered as SVG. Server render and Tier C fallback. */
export function Wordmark({ className = "", title = "UNSQL" }: { className?: string; title?: string }) {
  return (
    <svg
      className={className}
      viewBox={`0 0 ${WORDMARK_COLS} ${WORDMARK_ROWS}`}
      role="img"
      aria-label={title}
      shapeRendering="crispEdges"
      fill="currentColor"
    >
      {rects.map((r) => (
        <rect key={`${r.x}-${r.y}`} x={r.x + 0.03} y={r.y + 0.03} width={0.94} height={0.94} />
      ))}
    </svg>
  );
}
