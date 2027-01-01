import { useEffect, useMemo, useRef, useState } from "react";
import { commands } from "@/content/copy";
import { site } from "@/config/site";
import { navigate } from "@/lib/router";
import { scrollToY } from "@/lib/scroll";
import { scrollToId } from "@/lib/scroll";
import { useSite } from "@/lib/store";

/** Scroll to the moment in the 3D section where the chosen workflow shows its effect. */
function showCheck() {
  const el = document.querySelector<HTMLElement>('[data-section*="boundary"]');
  if (!el) return navigate("/");
  scrollToY(el.getBoundingClientRect().top + window.scrollY + 0.8 * Math.max(0, el.offsetHeight - window.innerHeight));
}

export function runCommand(cmd: string) {
  const s = useSite.getState();
  switch (cmd) {
    case "/ask":
      go("ask");
      break;
    case "/gate":
      go("the-gate");
      break;
    case "/install":
      navigate("/install");
      break;
    case "/docs":
      navigate("/docs");
      break;
    case "/safety":
      navigate("/safety");
      break;
    case "/workflow plan":
      s.setMode("plan");
      showCheck();
      break;
    case "/workflow build":
      s.setMode("build");
      showCheck();
      break;
    case "/github":
      window.open(site.repoUrl, "_blank", "noopener");
      break;
  }
}
function go(id: string) {
  if (window.location.pathname !== "/") {
    navigate(`/#${id}`);
  } else {
    scrollToId(id);
  }
}

function isTyping(t: EventTarget | null) {
  const el = t as HTMLElement | null;
  if (!el) return false;
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
}

export function CommandPalette() {
  const open = useSite((s) => s.paletteOpen);
  const setOpen = useSite((s) => s.setPalette);
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "/" && !e.metaKey && !e.ctrlKey && !e.altKey && !isTyping(e.target) && !useSite.getState().paletteOpen) {
        e.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setOpen]);

  useEffect(() => {
    if (open) {
      opener.current = document.activeElement as HTMLElement;
      setQ("");
      setActive(0);
      requestAnimationFrame(() => input.current?.focus());
    } else {
      opener.current?.focus?.();
    }
  }, [open]);

  const items = useMemo(() => {
    const n = q.trim().toLowerCase().replace(/^\//, "");
    return commands.filter((c) => !n || c.cmd.includes(n) || c.label.toLowerCase().includes(n));
  }, [q]);

  if (!open) return null;

  const run = (cmd: string) => {
    setOpen(false);
    window.setTimeout(() => runCommand(cmd), 30);
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => Math.min(items.length - 1, a + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(0, a - 1));
    } else if (e.key === "Enter" && items[active]) {
      e.preventDefault();
      run(items[active].cmd);
    } else if (e.key === "Tab") {
      // focus trap: cycle between the input and the close button only
      const f = panel.current?.querySelectorAll<HTMLElement>("input, button");
      if (!f || f.length === 0) return;
      const first = f[0];
      const last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-start justify-center bg-bg/80 px-4 pt-[12vh]" onMouseDown={(e) => e.target === e.currentTarget && setOpen(false)}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label="Commands"
        className="term w-full max-w-[640px]"
        onKeyDown={onKey}
      >
        <div className="flex items-center gap-3 border-b border-line px-4">
          <span className="text-blue" aria-hidden="true">
            /
          </span>
          <input
            ref={input}
            role="combobox"
            aria-expanded="true"
            aria-controls="palette-list"
            aria-activedescendant={items[active] ? `cmd-${active}` : undefined}
            aria-autocomplete="list"
            aria-label="Search commands"
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setActive(0);
            }}
            placeholder="Type a command"
            className="min-h-[52px] flex-1 border-0 bg-transparent font-[inherit] text-ink outline-none placeholder:text-muted"
          />
          <button type="button" className="btn" onClick={() => setOpen(false)} style={{ fontSize: "0.8125rem" }}>
            Esc
          </button>
        </div>
        <ul id="palette-list" role="listbox" aria-label="Commands" className="m-0 max-h-[50vh] list-none overflow-auto p-0">
          {items.map((c, i) => (
            <li
              key={c.cmd}
              id={`cmd-${i}`}
              role="option"
              aria-selected={i === active}
              onMouseEnter={() => setActive(i)}
              onClick={() => run(c.cmd)}
              className={`flex min-h-[48px] cursor-pointer items-center justify-between gap-4 px-4 ${
                i === active ? "bg-[var(--color-panel)]" : ""
              }`}
            >
              <span className="flex flex-wrap items-baseline gap-x-4">
                <span className={i === active ? "text-blue" : "text-ink"}>{c.cmd}</span>
                <span className="text-[0.8125rem] text-soft">{c.label}</span>
              </span>
              <span className="hidden text-[0.75rem] text-muted sm:inline">{c.hint}</span>
            </li>
          ))}
          {items.length === 0 && <li className="px-4 py-4 text-soft">Unknown command. Clear the search to see all commands.</li>}
        </ul>
        <p className="m-0 border-t border-line px-4 py-2 text-[0.75rem] text-muted">Up and Down move. Enter runs. Esc closes.</p>
      </div>
    </div>
  );
}
