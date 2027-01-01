import { create } from "zustand";
import { detectTier, type Tier } from "./capability";
import type { Decision, Mode } from "./timeline";

export interface AuditLine {
  id: number;
  time: string;
  risk: string;
  decision: "approved" | "denied";
}

interface SiteState {
  section: string;
  mode: Mode;
  decision: Decision;
  tier: Tier;
  paletteOpen: boolean;
  audit: AuditLine[];
  /** Hero hands a scenario to the Ask console. nonce makes repeats count. */
  askRequest: { id: string; nonce: number } | null;
  setSection: (s: string) => void;
  setMode: (m: Mode) => void;
  setTier: (t: Tier) => void;
  setPalette: (o: boolean) => void;
  decide: (d: "approved" | "denied") => void;
  resetDecision: () => void;
  requestAsk: (id: string) => void;
}

let auditId = 0;
const clock = () => new Date().toTimeString().slice(0, 8);

export const useSite = create<SiteState>((set, get) => ({
  section: "home",
  mode: "build",
  decision: "none",
  // Decided before the first render so the page height never changes after load. That keeps scroll
  // restoration on reload exact. Without JavaScript the visitor gets the static noscript page.
  tier: detectTier() as Tier,
  paletteOpen: false,
  audit: [],
  askRequest: null,
  setSection: (section) => set({ section }),
  setMode: (mode) => set({ mode, decision: "none" }),
  setTier: (tier) => set({ tier }),
  setPalette: (paletteOpen) => set({ paletteOpen }),
  decide: (d) => {
    if (get().decision !== "none" || get().mode !== "build") return;
    set((s) => ({
      decision: d,
      audit: [{ id: ++auditId, time: clock(), risk: "PROGRAMMABLE_EXECUTION", decision: d }, ...s.audit].slice(0, 6),
    }));
  },
  resetDecision: () => set({ decision: "none" }),
  requestAsk: (id) => set({ askRequest: { id, nonce: Date.now() } }),
}));

/** Scroll progress lives outside React. Readers poll the refs. */
export const progress = {
  page: { current: 0 },
  boundary: { current: 0 },
  stance: { current: 0 },
  life: { current: 0 },
};

export const viewer = {
  listeners: new Set<() => void>(),
  state: { open: false, index: 0, trigger: null as HTMLElement | null },
  open(index: number, trigger: HTMLElement | null) {
    this.state = { open: true, index, trigger };
    this.listeners.forEach((l) => l());
  },
  close() {
    const t = this.state.trigger;
    this.state = { ...this.state, open: false };
    this.listeners.forEach((l) => l());
    t?.focus();
  },
  go(index: number) {
    this.state = { ...this.state, index };
    this.listeners.forEach((l) => l());
  },
};
