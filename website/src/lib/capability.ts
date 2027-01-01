export type Tier = "A" | "B" | "C";

export interface CapabilityInput {
  webgl2: boolean;
  finePointer: boolean;
  width: number;
  reducedMotion: boolean;
  saveData: boolean;
  contextLost?: boolean;
  slow?: boolean;
}

/** Pure tier selection, unit-tested. */
export function selectTier(i: CapabilityInput): Tier {
  if (!i.webgl2 || i.reducedMotion || i.saveData || i.contextLost || i.slow) return "C";
  if (i.finePointer && i.width >= 1024) return "A";
  return "B";
}

export function dprCap(t: Tier, lowered = false): number {
  if (t === "A") return lowered ? 1.25 : 1.75;
  if (t === "B") return lowered ? 1 : 1.25;
  return 1;
}

export function hasWebGL2(): boolean {
  try {
    const c = document.createElement("canvas");
    const gl = c.getContext("webgl2");
    if (!gl) return false;
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return true;
  } catch {
    return false;
  }
}

/** `?tier=A|B|C` forces a tier and disables the slowness probe. Used for testing on machines without a GPU. */
export function forcedTier(): Tier | null {
  if (typeof window === "undefined") return null;
  const v = new URLSearchParams(window.location.search).get("tier");
  return v === "A" || v === "B" || v === "C" ? v : null;
}

export function detectTier(): Tier {
  if (typeof window === "undefined") return "C";
  const f = forcedTier();
  if (f) return f;
  const nav = navigator as Navigator & { connection?: { saveData?: boolean } };
  return selectTier({
    webgl2: hasWebGL2(),
    finePointer: window.matchMedia("(pointer: fine)").matches,
    width: window.innerWidth,
    reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    saveData: nav.connection?.saveData === true,
  });
}
