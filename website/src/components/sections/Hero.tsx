import { useEffect, useRef, useState } from "react";
import { copy } from "@/content/copy";
import { heroLoopScenarioIds, scenarios } from "@/content/scenarios";
import { release } from "@/config/release";
import { primaryCta } from "@/lib/releaseView";
import { useInView, useNearViewport, useReducedMotion } from "@/lib/hooks";
import { matchScenario } from "@/lib/match";
import { typingDelay } from "@/lib/motion";
import { Link } from "@/lib/router";
import { scrollToId } from "@/lib/scroll";
import { useSite } from "@/lib/store";
import { Wordmark } from "../Wordmark";
import { ShotButton } from "../Shot";
import { SqlBlock } from "../terminal/SqlBlock";
import { CanvasHost } from "../three/CanvasHost";
import { WordmarkScene } from "../three/WordmarkScene";

function HeroWordmark() {
  const tier = useSite((s) => s.tier);
  const setTier = useSite((s) => s.setTier);
  const ref = useRef<HTMLDivElement>(null);
  const near = useNearViewport(ref, "60%");
  const [shown, setShown] = useState(false);
  const live = tier !== "C" && near;
  useEffect(() => {
    if (!live) setShown(false);
  }, [live]);
  return (
    <div ref={ref} className="relative w-full text-blue" style={{ aspectRatio: "28 / 8", maxHeight: "30svh" }}>
      <Wordmark className={`absolute inset-0 h-full w-full ${shown ? "opacity-0" : ""}`} />
      {live && (
        <CanvasHost tier={tier} fov={20} position={[0, 0, 40]} onFail={() => setTier("C")} className="absolute inset-0">
          <WordmarkScene onShown={() => setShown(true)} />
        </CanvasHost>
      )}
    </div>
  );
}

/** Types questions A to D in a loop. Typing in it takes over. */
function HeroComposer() {
  const reduced = useReducedMotion();
  const wrap = useRef<HTMLDivElement>(null);
  const visible = useInView(wrap, 0.1);
  const [taken, setTaken] = useState(false);
  const [text, setText] = useState("");
  const [ghost, setGhost] = useState(0);
  const [idx, setIdx] = useState(0);
  const [msg, setMsg] = useState("");
  const requestAsk = useSite((s) => s.requestAsk);

  const sc = scenarios.find((s) => s.id === heroLoopScenarioIds[idx % heroLoopScenarioIds.length])!;

  useEffect(() => {
    if (taken) return;
    if (reduced) {
      setText(scenarios[0].question);
      setGhost(scenarios[0].sql.length);
      return;
    }
    if (!visible) return;
    let dead = false;
    const timers: number[] = [];
    const wait = (ms: number) => new Promise<void>((r) => timers.push(window.setTimeout(r, ms)));
    (async () => {
      let i = idx;
      while (!dead) {
        const s = scenarios.find((x) => x.id === heroLoopScenarioIds[i % heroLoopScenarioIds.length])!;
        setIdx(i);
        setGhost(0);
        setText("");
        for (let c = 1; c <= s.question.length && !dead; c++) {
          setText(s.question.slice(0, c));
          await wait(typingDelay(c, i + 3));
        }
        await wait(500);
        for (let l = 1; l <= Math.min(s.sql.length, 6) && !dead; l++) {
          setGhost(l);
          await wait(140);
        }
        await wait(2600);
        i += 1;
      }
    })();
    return () => {
      dead = true;
      timers.forEach(clearTimeout);
    };
    // idx is read once at start; the loop advances it itself
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taken, reduced, visible]);

  const submit = () => {
    const m = matchScenario(text);
    setMsg(copy.hero.takeover);
    requestAsk(m.id);
    scrollToId("ask");
  };

  return (
    <div ref={wrap}>
      <div className="term">
        <div className="flex items-center gap-3 px-4">
          <span className="h-5 w-[3px] bg-blue" aria-hidden="true" />
          <label htmlFor="hero-composer" className="sr-only">
            Describe what you want to do
          </label>
          <input
            id="hero-composer"
            value={text}
            readOnly={!taken}
            placeholder={copy.hero.placeholder}
            onFocus={() => {
              if (!taken) {
                setTaken(true);
                setText("");
                setGhost(0);
              }
            }}
            onChange={(e) => {
              setTaken(true);
              setText(e.target.value);
              setMsg("");
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && text.trim()) {
                e.preventDefault();
                submit();
              }
            }}
            autoComplete="off"
            spellCheck={false}
            className={`min-h-[52px] min-w-0 flex-1 border-0 bg-transparent font-[inherit] text-[0.9375rem] text-ink outline-none placeholder:text-muted ${!taken && text ? "caret" : ""}`}
          />
          <button type="button" className="btn" onClick={submit} disabled={!text.trim()}>
            Ask
          </button>
        </div>
        <div className="flex items-center justify-between border-t border-line px-4 py-2 text-[0.8125rem] text-muted">
          <span>
            <span className="text-blue">Build</span> / nvidia/nemotron-3.5-lightning-30b-a3b
          </span>
          <span className="hidden sm:inline">Enter Submit</span>
        </div>
        <div className="h-[12.5rem] overflow-hidden border-t border-line opacity-70" aria-hidden="true">
          {!taken && ghost > 0 && <SqlBlock lines={sc.sql} shown={ghost} label="Ghost SQL" />}
        </div>
      </div>
      <p className="label mt-2 min-h-[1.65em]" aria-live="polite">
        {msg || "Recorded questions. Type your own and press Enter."}
      </p>
    </div>
  );
}

function ScanReveal() {
  const box = useRef<HTMLDivElement>(null);
  const line = useRef<HTMLDivElement>(null);
  const tier = useSite((s) => s.tier);
  const reduced = useReducedMotion();
  const animate = tier !== "C" && !reduced;
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    if (!animate) {
      el.style.setProperty("--scan-rest", "0%");
      el.style.transform = "none";
      if (line.current) line.current.style.display = "none";
      return;
    }
    let raf = 0;
    const update = () => {
      raf = 0;
      const r = el.getBoundingClientRect();
      const vh = window.innerHeight;
      const p = Math.min(1, Math.max(0, (vh * 0.92 - r.top) / (r.height * 0.9)));
      el.style.setProperty("--scan-rest", `${(1 - p) * 100}%`);
      el.style.transform = `translateY(${(1 - p) * 36}px)`;
      if (line.current) {
        line.current.style.top = `${p * 100}%`;
        line.current.style.opacity = p > 0 && p < 1 ? "1" : "0";
      }
    };
    const on = () => {
      if (!raf) raf = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", on, { passive: true });
    window.addEventListener("resize", on);
    return () => {
      window.removeEventListener("scroll", on);
      window.removeEventListener("resize", on);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [animate]);
  return (
    <div className="relative">
      <div ref={box} className="scan-reveal will-change-transform">
        <ShotButton file="01-home.png" eager />
      </div>
      <div ref={line} className="scan-line" style={{ opacity: 0 }} aria-hidden="true" />
    </div>
  );
}

export function Hero() {
  const cta = primaryCta(release);
  return (
    <section id="home" data-section="home" aria-labelledby="hero-h" className="relative">
      <div className="wrap flex min-h-[100svh] flex-col justify-end pb-14 pt-[76px]">
        <HeroWordmark />
        <h1 id="hero-h" className="mt-6 text-[clamp(2rem,5vw,4.5rem)] font-bold leading-none tracking-[-0.04em] text-ink">
          Talk to your database.
          <br />
          Keep the last word.
        </h1>
        <div className="mt-8 grid items-start gap-8 lg:grid-cols-12">
          <div className="lg:col-span-5">
            <p className="body m-0">{copy.hero.line}</p>
            <div className="mt-6 flex flex-wrap gap-3">
              <Link to={cta.to} className="btn btn-primary">
                {cta.label}
              </Link>
              <a className="btn" href={release.repoUrl} target="_blank" rel="noreferrer">
                {copy.hero.secondary}
                                <span className="sr-only"> (opens in a new tab)</span>
              </a>
            </div>
          </div>
          <div className="lg:col-span-7">
            <HeroComposer />
          </div>
        </div>
      </div>
      <div className="wrap pb-24">
        <p className="label mb-3">
          Home screen. Captured on Oracle 23 with nvidia/nemotron-3.5-lightning-30b-a3b.
        </p>
        <ScanReveal />
      </div>
    </section>
  );
}
