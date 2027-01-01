import { useEffect, useRef } from "react";
import { site } from "@/config/site";
import { Header } from "@/components/chrome/Header";
import { StatusBar } from "@/components/chrome/StatusBar";
import { CommandPalette } from "@/components/chrome/CommandPalette";
import { ImageViewer } from "@/components/chrome/ImageViewer";
import { Boot } from "@/components/sections/Boot";
import { Hero } from "@/components/sections/Hero";
import { Stance } from "@/components/sections/Stance";
import { Boundary } from "@/components/sections/Boundary";
import { AskConsole } from "@/components/sections/AskConsole";
import { GateSection } from "@/components/sections/GateSection";
import { SpecialLife } from "@/components/sections/SpecialLife";
import { Databases, Faq, Footer, Limits, Repo } from "@/components/sections/Misc";
import { Install } from "@/components/sections/Install";
import { DocsPage, InstallPage, NotFoundPage, SafetyPage } from "@/pages/Pages";
import { useLocation, useRouteScroll } from "@/lib/router";
import { ScrollTrigger, startLenis, stopLenis, trackSection, watchRefresh, scrollToId } from "@/lib/scroll";
import { useSite } from "@/lib/store";

function Home() {
  return (
    <>
      <Hero />
      <Stance />
      <Boundary />
      <AskConsole />
      <GateSection />
      <SpecialLife />
      <Limits />
      <Databases />
      <Install />
      <Repo />
      <Faq />
    </>
  );
}

const TITLES: Record<string, string> = {
  "/": site.title,
  "/docs": "Docs · UNSQL",
  "/safety": "Safety · UNSQL",
  "/install": "Install · UNSQL",
};

function useSeo(path: string, known: boolean) {
  useEffect(() => {
    const base = "/" + (path.split("/")[1] ?? "");
    document.title = known ? (TITLES[base === "/" ? "/" : base] ?? site.title) : "Unknown command · UNSQL";
    if (site.url) {
      let l = document.querySelector<HTMLLinkElement>('link[rel="canonical"]');
      if (!l) {
        l = document.createElement("link");
        l.rel = "canonical";
        document.head.appendChild(l);
      }
      l.href = site.url + (path === "/" ? "/" : base);
    }
  }, [path, known]);
}

export default function App() {
  const { path, hash } = useLocation();
  const tier = useSite((s) => s.tier);
  const setSection = useSite((s) => s.setSection);
  const prevTier = useRef(tier);

  const first = "/" + (path.split("/")[1] ?? "");
  const known = path === "/" || ["/docs", "/safety", "/install"].includes(first);
  useSeo(path, known);
  useRouteScroll(first === "/docs" ? "/docs" : path, first === "/docs" ? "" : hash);

  useEffect(() => {
    if (tier === "A") startLenis();
    return () => stopLenis();
  }, [tier]);

  useEffect(() => watchRefresh(), []);

  // dropping to Tier C keeps the visitor at the section they were reading
  useEffect(() => {
    const was = prevTier.current;
    prevTier.current = tier;
    if (tier === "C" && was !== "C") {
      const target = useSite.getState().section;
      const idMap: Record<string, string> = { boundary: "the-boundary", gate: "the-gate", life: "life" };
      requestAnimationFrame(() => scrollToId(idMap[target] ?? target, true));
    }
    const t = window.setTimeout(() => ScrollTrigger.refresh(), 150);
    return () => window.clearTimeout(t);
  }, [tier]);

  // section name follows scroll
  useEffect(() => {
    if (path !== "/") {
      setSection(known ? first.slice(1) : "not-found");
      return;
    }
    const kills: (() => void)[] = [];
    const t = window.setTimeout(() => {
      document.querySelectorAll<HTMLElement>("[data-section]").forEach((el) => kills.push(trackSection(el, el.dataset.section!, setSection)));
    }, 120);
    return () => {
      window.clearTimeout(t);
      kills.forEach((k) => k());
    };
  }, [path, tier, known, first, setSection]);

  let page;
  if (path === "/") page = <Home />;
  else if (first === "/docs") page = <DocsPage />;
  else if (path === "/safety") page = <SafetyPage />;
  else if (path === "/install") page = <InstallPage />;
  else page = <NotFoundPage />;

  return (
    <>
      <a
        href="#main"
        className="fixed left-3 top-3 z-[100] -translate-y-20 border border-blue bg-bg px-4 py-3 text-blue focus:translate-y-0"
        onClick={(e) => {
          e.preventDefault();
          document.getElementById("main")?.focus();
          scrollToId("main", true);
        }}
      >
        Skip to content
      </a>
      <Header />
      <main id="main" tabIndex={-1} className="outline-none">
        {page}
      </main>
      <Footer />
      <StatusBar />
      <CommandPalette />
      <ImageViewer />
      {path === "/" && <Boot />}
    </>
  );
}
