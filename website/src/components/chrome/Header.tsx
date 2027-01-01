import { Stars } from "./Stars";
import { useEffect, useState } from "react";
import { Link } from "@/lib/router";
import { NAV, site } from "@/config/site";
import { useSite } from "@/lib/store";
import { setTheme, useTheme } from "@/lib/theme";
import { Wordmark } from "../Wordmark";

function ThemeToggle() {
  const theme = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button type="button" className="btn" onClick={() => setTheme(next)} aria-label={`Switch to ${next} theme`}>
      {next === "light" ? "Light" : "Dark"}
    </button>
  );
}

export function Header() {
  const [solid, setSolid] = useState(false);
  const [open, setOpen] = useState(false);
  const setPalette = useSite((s) => s.setPalette);

  useEffect(() => {
    const on = () => setSolid(window.scrollY > 24);
    on();
    window.addEventListener("scroll", on, { passive: true });
    return () => window.removeEventListener("scroll", on);
  }, []);

  return (
    <header
      className={`fixed inset-x-0 top-0 z-40 border-b transition-colors duration-150 ${
        solid || open ? "border-line bg-bg" : "border-transparent bg-transparent"
      }`}
    >
      <div className="wrap flex min-h-[56px] items-center justify-between gap-4">
        <Link to="/" aria-label="UNSQL home" className="flex min-h-[44px] items-center text-blue">
          <Wordmark className="h-5 w-auto" />
        </Link>
        <nav aria-label="Primary" className="hidden items-center gap-1 lg:flex">
          {NAV.map((n) => (
            <Link key={n.label} to={n.to} className="flex min-h-[44px] items-center px-3 text-[0.875rem] text-soft hover:text-ink">
              {n.label}
            </Link>
          ))}
        </nav>
        <div className="flex items-center gap-2">
          <Stars />
          <ThemeToggle />
          <button type="button" className="btn hidden sm:inline-flex" onClick={() => setPalette(true)} aria-haspopup="dialog">
            Commands <span className="text-muted">/</span>
          </button>
          <button
            type="button"
            className="btn lg:hidden"
            aria-expanded={open}
            aria-controls="mobile-nav"
            onClick={() => setOpen((o) => !o)}
          >
            {open ? "Close" : "Menu"}
          </button>
        </div>
      </div>
      {open && (
        <nav id="mobile-nav" aria-label="Primary mobile" className="wrap border-t border-line pb-4 lg:hidden">
          <ul className="m-0 list-none p-0">
            {NAV.map((n) => (
              <li key={n.label}>
                <Link to={n.to} onClick={() => setOpen(false)} className="flex min-h-[48px] items-center text-soft">
                  {n.label}
                </Link>
              </li>
            ))}
            <li>
              <a href={site.repoUrl} target="_blank" rel="noreferrer" className="flex min-h-[48px] items-center text-soft">
                GitHub
              </a>
            </li>
            <li>
              <button
                type="button"
                className="btn mt-2 w-full"
                onClick={() => {
                  setOpen(false);
                  setPalette(true);
                }}
              >
                Commands
              </button>
            </li>
          </ul>
        </nav>
      )}
    </header>
  );
}
