import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { shots } from "@/content/screenshots";
import { viewer } from "@/lib/store";
import { ShotImage } from "../Shot";

const sub = (l: () => void) => {
  viewer.listeners.add(l);
  return () => viewer.listeners.delete(l);
};

export function ImageViewer() {
  const st = useSyncExternalStore(sub, () => viewer.state);
  if (!st.open) return null;
  return <Viewer index={st.index} />;
}

function Viewer({ index }: { index: number }) {
  const shot = shots[index];
  const vis = shot.crop ?? { w: shot.w, h: shot.h };
  const [t, setT] = useState({ x: 0, y: 0, k: 1 });
  const ptrs = useRef(new Map<number, { x: number; y: number }>());
  const last = useRef<{ d: number; k: number } | null>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => setT({ x: 0, y: 0, k: 1 }), [index]);
  useEffect(() => {
    closeBtn.current?.focus();
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);

  const zoom = useCallback((f: number) => setT((s) => ({ ...s, k: Math.min(6, Math.max(1, s.k * f)), ...(s.k * f <= 1 ? { x: 0, y: 0 } : {}) })), []);
  const go = useCallback((d: number) => viewer.go((index + d + shots.length) % shots.length), [index]);

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      viewer.close();
    } else if (e.key === "ArrowLeft") go(-1);
    else if (e.key === "ArrowRight") go(1);
    else if (e.key === "+" || e.key === "=") zoom(1.3);
    else if (e.key === "-") zoom(1 / 1.3);
    else if (e.key === "0") setT({ x: 0, y: 0, k: 1 });
    else if (e.key === "Tab") {
      const f = root.current?.querySelectorAll<HTMLElement>("button");
      if (!f?.length) return;
      const a = f[0];
      const b = f[f.length - 1];
      if (e.shiftKey && document.activeElement === a) {
        e.preventDefault();
        b.focus();
      } else if (!e.shiftKey && document.activeElement === b) {
        e.preventDefault();
        a.focus();
      }
    }
  };

  const down = (e: React.PointerEvent) => {
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    ptrs.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
  };
  const move = (e: React.PointerEvent) => {
    const p = ptrs.current.get(e.pointerId);
    if (!p) return;
    const dx = e.clientX - p.x;
    const dy = e.clientY - p.y;
    ptrs.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (ptrs.current.size === 2) {
      const [a, b] = [...ptrs.current.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      if (last.current) {
        const f = d / last.current.d;
        setT((s) => ({ ...s, k: Math.min(6, Math.max(1, s.k * f)) }));
      }
      last.current = { d, k: 0 };
    } else if (t.k > 1) {
      setT((s) => ({ ...s, x: s.x + dx, y: s.y + dy }));
    }
  };
  const up = (e: React.PointerEvent) => {
    ptrs.current.delete(e.pointerId);
    last.current = null;
  };

  return (
    <div
      ref={root}
      role="dialog"
      aria-modal="true"
      aria-label={`Screenshot: ${shot.title}`}
      className="fixed inset-0 z-[70] flex flex-col bg-bg"
      onKeyDown={onKey}
    >
      <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
        <p className="m-0 min-w-0 truncate text-[0.8125rem] text-soft">
          {index + 1} / {shots.length} · {shot.title}
        </p>
        <div className="flex flex-wrap gap-1">
          <button type="button" className="btn" onClick={() => go(-1)} aria-label="Previous screenshot">
            Prev
          </button>
          <button type="button" className="btn" onClick={() => go(1)} aria-label="Next screenshot">
            Next
          </button>
          <button type="button" className="btn" onClick={() => zoom(1 / 1.3)} aria-label="Zoom out">
            −
          </button>
          <button type="button" className="btn" onClick={() => zoom(1.3)} aria-label="Zoom in">
            +
          </button>
          <button type="button" className="btn" onClick={() => setT({ x: 0, y: 0, k: 1 })}>
            Reset
          </button>
          <button ref={closeBtn} type="button" className="btn btn-primary" onClick={() => viewer.close()}>
            Close
          </button>
        </div>
      </div>
      <div
        className="relative flex flex-1 items-center justify-center overflow-hidden"
        style={{ touchAction: "none", cursor: t.k > 1 ? "grab" : "default" }}
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={up}
        onPointerCancel={up}
        onWheel={(e) => zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15)}
        onDoubleClick={() => setT((s) => (s.k > 1 ? { x: 0, y: 0, k: 1 } : { ...s, k: 2.5 }))}
      >
        <div
          style={{
            width: `min(96vw, calc((100svh - 64px) * ${vis.w / vis.h}))`,
            transform: `translate(${t.x}px, ${t.y}px) scale(${t.k})`,
            transformOrigin: "center",
            willChange: "transform",
          }}
        >
          <ShotImage shot={shot} eager />
        </div>
      </div>
      <p className="m-0 border-t border-line px-3 py-2 text-[0.75rem] text-muted">
        Arrow keys change image. + and − zoom. Drag to pan when zoomed. Esc closes. Captured on Oracle 23 with
        nvidia/nemotron-3.5-lightning-30b-a3b.
      </p>
    </div>
  );
}
