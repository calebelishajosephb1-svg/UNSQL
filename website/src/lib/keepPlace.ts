import { useSite } from "./store";

const sectionAtMiddle = () =>
  [...document.querySelectorAll<HTMLElement>("[data-section]")].find((e) => {
    const r = e.getBoundingClientRect();
    return r.top <= window.innerHeight / 2 && r.bottom > window.innerHeight / 2;
  });

/** A tier change alters section heights. Keep the visitor in the section they were reading. */
export function keepPlaceOnTierChange() {
  return useSite.subscribe((next, prev) => {
    if (next.tier === prev.tier || window.scrollY === 0) return;
    const el = sectionAtMiddle();
    if (!el) return;
    const name = el.dataset.section;
    const before = el.getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, -before.top / before.height));
    const restore = () => {
      const now = document.querySelector<HTMLElement>(`[data-section="${name}"]`);
      if (!now) return;
      const r = now.getBoundingClientRect();
      window.scrollTo({ top: window.scrollY + r.top + ratio * r.height, behavior: "instant" });
    };
    requestAnimationFrame(() => requestAnimationFrame(restore));
    window.setTimeout(restore, 250);
  });
}
