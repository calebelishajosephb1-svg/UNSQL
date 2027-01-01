import { useEffect, useState, useSyncExternalStore, type RefObject } from "react";
import { fetchRepoData, readCache, writeCache, type RepoData } from "./github";

/** True while the element is within `margin` of the viewport. Used to mount at most one canvas at a time. */
export function useNearViewport(ref: RefObject<Element | null>, margin = "100%") {
  const [near, setNear] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver(([e]) => setNear(e.isIntersecting), { rootMargin: `${margin} 0px ${margin} 0px` });
    io.observe(el);
    return () => io.disconnect();
  }, [ref, margin]);
  return near;
}

export function useInView(ref: RefObject<Element | null>, threshold = 0.2) {
  const [v, setV] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver(([e]) => setV(e.isIntersecting), { threshold });
    io.observe(el);
    return () => io.disconnect();
  }, [ref, threshold]);
  return v;
}

const mq = "(prefers-reduced-motion: reduce)";
export function useReducedMotion() {
  return useSyncExternalStore(
    (cb) => {
      const m = window.matchMedia(mq);
      m.addEventListener("change", cb);
      return () => m.removeEventListener("change", cb);
    },
    () => window.matchMedia(mq).matches,
    () => false,
  );
}

const narrowQ = "(max-width: 767px)";
export function useNarrow() {
  return useSyncExternalStore(
    (cb) => {
      const m = window.matchMedia(narrowQ);
      m.addEventListener("change", cb);
      return () => m.removeEventListener("change", cb);
    },
    () => window.matchMedia(narrowQ).matches,
    () => false,
  );
}

let repoState: RepoData | undefined;
let repoPromise: Promise<void> | null = null;
const repoListeners = new Set<() => void>();
function loadRepo() {
  if (repoPromise) return;
  const cached = readCache();
  if (cached) {
    repoState = cached;
    return;
  }
  repoPromise = fetchRepoData().then((d) => {
    repoState = d;
    if (Object.keys(d).length > 0) writeCache(d);
    repoListeners.forEach((l) => l());
  });
}

/** Live repository data. Items that failed to load are simply absent. */
export function useRepo(): RepoData | undefined {
  useEffect(() => {
    loadRepo();
    if (repoState) repoListeners.forEach((l) => l());
  }, []);
  return useSyncExternalStore(
    (cb) => {
      repoListeners.add(cb);
      return () => repoListeners.delete(cb);
    },
    () => repoState,
    () => undefined,
  );
}
