import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import Lenis from "lenis";
import { progress } from "./store";

gsap.registerPlugin(ScrollTrigger);

let lenis: Lenis | null = null;
let tickerCb: ((t: number) => void) | null = null;

export function startLenis() {
  if (lenis) return;
  gsap.ticker.lagSmoothing(0);
  lenis = new Lenis({ duration: 1.05, smoothWheel: true });
  lenis.on("scroll", ScrollTrigger.update);
  tickerCb = (t: number) => lenis?.raf(t * 1000);
  gsap.ticker.add(tickerCb);
}

export function stopLenis() {
  if (tickerCb) gsap.ticker.remove(tickerCb);
  tickerCb = null;
  lenis?.destroy();
  lenis = null;
}

const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export function scrollToTop(immediate = false) {
  if (lenis) lenis.scrollTo(0, { immediate });
  else window.scrollTo({ top: 0, behavior: immediate || reduced() ? "auto" : "smooth" });
}

export function scrollToId(id: string, immediate = false) {
  const el = document.getElementById(id);
  if (!el) return;
  if (lenis) lenis.scrollTo(el, { offset: -56, immediate });
  else el.scrollIntoView({ behavior: immediate || reduced() ? "auto" : "smooth", block: "start" });
}

export function scrollToY(y: number) {
  if (lenis) lenis.scrollTo(y);
  else window.scrollTo({ top: y, behavior: reduced() ? "auto" : "smooth" });
}

/** One ScrollTrigger writes progress for a tall section to a mutable ref. */
export function trackProgress(el: HTMLElement, ref: { current: number }, onUpdate?: (p: number) => void) {
  const st = ScrollTrigger.create({
    trigger: el,
    start: "top top",
    end: "bottom bottom",
    onUpdate: (self) => {
      ref.current = self.progress;
      onUpdate?.(self.progress);
    },
    onRefresh: (self) => {
      ref.current = self.progress;
      onUpdate?.(self.progress);
    },
  });
  ref.current = st.progress;
  onUpdate?.(st.progress);
  return () => st.kill();
}

export function trackSection(el: HTMLElement, name: string, set: (s: string) => void) {
  const st = ScrollTrigger.create({
    trigger: el,
    start: "top 55%",
    end: "bottom 55%",
    onToggle: (self) => self.isActive && set(name),
  });
  return () => st.kill();
}

/** Page scroll percent, written straight to the DOM by the status bar. */
export function pagePercent(): number {
  const max = document.documentElement.scrollHeight - window.innerHeight;
  const v = max > 0 ? window.scrollY / max : 0;
  progress.page.current = Math.min(1, Math.max(0, v));
  return Math.round(progress.page.current * 100);
}

let lastW = 0;
let timer = 0;
/** Refresh after fonts and images load and on debounced width changes. Height-only changes are ignored. */
export function watchRefresh() {
  lastW = window.innerWidth;
  const refresh = () => ScrollTrigger.refresh();
  document.fonts?.ready.then(refresh);
  const onLoad = () => refresh();
  window.addEventListener("load", onLoad);
  const onResize = () => {
    if (window.innerWidth === lastW) return;
    lastW = window.innerWidth;
    window.clearTimeout(timer);
    timer = window.setTimeout(refresh, 200);
  };
  window.addEventListener("resize", onResize);
  const imgs = (e: Event) => e.target instanceof HTMLImageElement && refresh();
  document.addEventListener("load", imgs, true);
  return () => {
    window.removeEventListener("load", onLoad);
    window.removeEventListener("resize", onResize);
    document.removeEventListener("load", imgs, true);
    window.clearTimeout(timer);
  };
}

export { ScrollTrigger, gsap };
