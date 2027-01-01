import { site } from "@/config/site";
import { useSite } from "@/lib/store";

const NAMES: Record<string, string> = {
  home: "home",
  stance: "stance",
  boundary: "the-boundary",
  ask: "ask",
  gate: "the-gate",
  life: "life-of-a-special",
  limits: "limits",
  databases: "databases",
  install: "install",
  repo: "repository",
  faq: "faq",
  docs: "docs",
  safety: "safety",
  "not-found": "unknown-command",
};

/** Styled as the TUI footer. Scroll percent is written to the DOM, never to React state. */
export function StatusBar() {
  const section = useSite((s) => s.section);
  const mode = useSite((s) => s.mode);
  const policy = mode === "plan" ? "read-only (policy)" : "read-write (policy)";
  const name = NAMES[section] ?? section;
  return (
    <div
      role="region"
      aria-label="Status bar"
      className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-bg text-[0.8125rem] text-muted"
      style={{ paddingBottom: "env(safe-area-inset-bottom, 0px)" }}
    >
      <div className="wrap flex h-[36px] items-center justify-between gap-4 whitespace-nowrap">
        <p className="m-0 hidden min-w-0 truncate md:block">
          db: demo <span aria-hidden="true">/</span> section: <span className="text-soft">{name}</span>{" "}
          <span aria-hidden="true">/</span> <span className={mode === "plan" ? "text-mint" : "text-soft"}>{policy}</span>
        </p>
        <p className="m-0 min-w-0 truncate md:hidden">
          <span className="text-soft">{name}</span> <span aria-hidden="true">/</span>{" "}
          <span className={mode === "plan" ? "text-mint" : "text-soft"}>{mode}</span>
        </p>
        <p className="m-0 shrink-0">
          <span className="hidden md:inline">
            UNSQL v{site.version}
          </span>
        </p>
      </div>
    </div>
  );
}
