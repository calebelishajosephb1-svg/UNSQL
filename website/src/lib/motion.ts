export const motion = {
  fast: 120,
  base: 220,
  slow: 600,
  ease: "cubic-bezier(.2,.8,.2,1)",
  typingMin: 24,
  typingMax: 45,
  rowStagger: 45,
} as const;

/** Small, fast, seeded PRNG so every run of an effect looks the same. */
export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Delay in ms before the character at `index`, 24 to 45 ms with seeded variation. */
export function typingDelay(index: number, seed = 7): number {
  const r = mulberry32(seed + index * 131)();
  return Math.round(motion.typingMin + r * (motion.typingMax - motion.typingMin));
}

export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

export const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));
export const smoothstep = (a: number, b: number, v: number) => {
  const t = clamp((v - a) / (b - a));
  return t * t * (3 - 2 * t);
};
