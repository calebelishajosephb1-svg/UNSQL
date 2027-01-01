import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { Component, useEffect, useRef, useState, type ReactNode } from "react";
import { dprCap, forcedTier, type Tier } from "@/lib/capability";

/** Set by the active canvas so code outside React Three Fiber can request a frame. */
export const frame = { invalidate: () => {} };

/** Pointer in NDC relative to the active canvas, plus a pending click. */
export const pointer = { x: 0, y: 0, inside: false, down: null as { x: number; y: number } | null };

class Guard extends Component<{ onError: () => void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(err: unknown) {
    console.error("3D scene failed, falling back to Tier C:", err);
    this.props.onError();
  }
  render() {
    return this.state.failed ? null : this.props.children;
  }
}

function Bridge({ onSlow }: { onSlow: () => void }) {
  const invalidate = useThree((s) => s.invalidate);
  const samples = useRef<number[]>([]);
  const start = useRef(0);
  const done = useRef(false);
  useEffect(() => {
    frame.invalidate = invalidate;
    return () => {
      frame.invalidate = () => {};
    };
  }, [invalidate]);
  useFrame((_, delta) => {
    if (done.current) return;
    const now = performance.now();
    if (!start.current) start.current = now;
    if (samples.current.length < 5 && now - start.current < 400) {
      samples.current.push(-1); // ignore shader compile frames
      return;
    }
    samples.current.push(delta * 1000);
    if (now - start.current > 2400 && samples.current.length > 12) {
      done.current = true;
      const real = samples.current.filter((v) => v >= 0).sort((a, b) => a - b);
      const median = real[Math.floor(real.length / 2)];
      if (median > 28) onSlow();
    }
  });
  return null;
}

export function CanvasHost({
  tier,
  fov,
  position,
  onFail,
  children,
  className = "",
}: {
  tier: Tier;
  fov: number;
  position: [number, number, number];
  onFail: () => void;
  children: ReactNode;
  className?: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [lowered, setLowered] = useState(false);
  const slowCount = useRef(0);
  const alive = useRef(true);
  const active = useRef<HTMLCanvasElement | null>(null);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const rect = () => el.getBoundingClientRect();
    const move = (e: PointerEvent) => {
      const r = rect();
      pointer.x = ((e.clientX - r.left) / r.width) * 2 - 1;
      pointer.y = -(((e.clientY - r.top) / r.height) * 2 - 1);
      pointer.inside = Math.abs(pointer.x) <= 1 && Math.abs(pointer.y) <= 1;
      frame.invalidate();
    };
    const down = (e: PointerEvent) => {
      const r = rect();
      const x = ((e.clientX - r.left) / r.width) * 2 - 1;
      const y = -(((e.clientY - r.top) / r.height) * 2 - 1);
      if (Math.abs(x) <= 1 && Math.abs(y) <= 1) {
        pointer.down = { x, y };
        frame.invalidate();
      }
    };
    window.addEventListener("pointermove", move, { passive: true });
    window.addEventListener("pointerdown", down, { passive: true });
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerdown", down);
      pointer.inside = false;
    };
  }, []);

  const onSlow = () => {
    if (forcedTier()) return;
    slowCount.current += 1;
    if (slowCount.current === 1) setLowered(true);
    else onFail();
  };

  return (
    <div ref={box} className={className} aria-hidden="true">
      <Guard onError={onFail}>
        <Canvas
          key={lowered ? "low" : "full"}
          frameloop="demand"
          flat
          dpr={[1, dprCap(tier, lowered)]}
          camera={{ fov, position, near: 0.1, far: 200 }}
          gl={{ antialias: true, alpha: true, powerPreference: "high-performance" }}
          onCreated={({ gl }) => {
            const el = gl.domElement;
            active.current = el;
            el.addEventListener("webglcontextlost", (e) => {
              e.preventDefault();
              // R3F forces a context loss when it unmounts a canvas. Only a loss on the live canvas is a failure.
              window.setTimeout(() => {
                if (alive.current && active.current === el) onFail();
              }, 50);
            });
          }}
        >
          <Bridge onSlow={onSlow} />
          {children}
        </Canvas>
      </Guard>
    </div>
  );
}
