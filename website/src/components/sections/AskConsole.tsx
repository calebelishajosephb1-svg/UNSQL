import { useCallback, useEffect, useRef, useState } from "react";
import { copy } from "@/content/copy";
import { scenarioLabels, scenarios, type Scenario } from "@/content/scenarios";
import { site } from "@/config/site";
import { useInView, useReducedMotion } from "@/lib/hooks";
import { motion, typingDelay } from "@/lib/motion";
import { useSite } from "@/lib/store";
import { ShotButton } from "../Shot";
import { ResultTable } from "../terminal/ResultTable";
import { SqlBlock } from "../terminal/SqlBlock";
import { TerminalFrame } from "../terminal/TerminalFrame";

type Status = "idle" | "typing" | "running" | "streaming" | "done";
interface View {
  typed: string;
  status: Status;
  sql: number;
  rows: number;
}
const full = (s: Scenario): View => ({ typed: s.request, status: "done", sql: s.sql.length, rows: s.rows.length });

export function AskConsole() {
  const reduced = useReducedMotion();
  const [sel, setSel] = useState<Scenario["id"]>("A");
  const [view, setView] = useState<View>(() => full(scenarios[0]));
  const [flipped, setFlipped] = useState(false);
  const cancel = useRef<() => void>(() => {});
  const touched = useRef(false);
  const box = useRef<HTMLDivElement>(null);
  const visible = useInView(box, 0.35);
  const askRequest = useSite((s) => s.askRequest);
  const seenReq = useRef(0);
  const sc = scenarios.find((s) => s.id === sel)!;

  const start = useCallback(
    (id: Scenario["id"]) => {
      cancel.current();
      const s = scenarios.find((x) => x.id === id)!;
      setSel(id);
      setFlipped(false);
      if (reduced) {
        setView(full(s));
        return;
      }
      let dead = false;
      const timers: number[] = [];
      cancel.current = () => {
        dead = true;
        timers.forEach(clearTimeout);
      };
      const wait = (ms: number) => new Promise<void>((r) => timers.push(window.setTimeout(r, ms)));
      (async () => {
        setView({ typed: "", status: "typing", sql: 0, rows: 0 });
        for (let c = 1; c <= s.request.length; c++) {
          if (dead) return;
          setView((v) => ({ ...v, typed: s.request.slice(0, c) }));
          await wait(typingDelay(c));
        }
        await wait(motion.base);
        if (dead) return;
        setView((v) => ({ ...v, status: "running" }));
        await wait(motion.slow);
        for (let l = 1; l <= s.sql.length; l++) {
          if (dead) return;
          setView((v) => ({ ...v, status: "streaming", sql: l }));
          await wait(motion.base);
        }
        await wait(motion.fast);
        if (dead) return;
        setView((v) => ({ ...v, status: "done" }));
        for (let r = 1; r <= s.rows.length; r++) {
          await wait(motion.rowStagger);
          if (dead) return;
          setView((v) => ({ ...v, rows: r }));
        }
      })();
    },
    [reduced],
  );

  useEffect(() => () => cancel.current(), []);

  // first time the console is on screen: run question A once, unless the visitor already chose
  useEffect(() => {
    if (visible && !touched.current && !reduced) {
      touched.current = true;
      start("A");
    }
  }, [visible, reduced, start]);

  useEffect(() => {
    if (askRequest && askRequest.nonce !== seenReq.current) {
      seenReq.current = askRequest.nonce;
      touched.current = true;
      start(askRequest.id as Scenario["id"]);
    }
  }, [askRequest, start]);

  const choose = (id: Scenario["id"]) => {
    touched.current = true;
    start(id);
  };

  const done = view.status === "done" && view.rows === sc.rows.length;
  const statusLine =
    view.status === "running" || view.status === "streaming" ? (
      <span className="tag tag-amber">[STATUS: RUNNING]</span>
    ) : view.status === "done" ? (
      <span className="tag tag-mint">[SUCCESS]</span>
    ) : view.status === "typing" ? (
      <span className="tag tag-muted">[STATUS: WAITING]</span>
    ) : null;

  return (
    <section id="ask" data-section="ask" aria-labelledby="ask-h" className="border-t border-line py-24 md:py-32">
      <div className="wrap">
        <h2 id="ask-h" className="h2 m-0 max-w-[18ch]">
          {copy.ask.heading}
        </h2>
        <p className="body mt-5">{copy.ask.intro}</p>

        <div ref={box} className="mt-10 grid gap-8 md:grid-cols-12">
          {/* questions: chips on mobile, list on desktop */}
          <div className="md:order-2 md:col-span-4">
            <p className="label m-0 mb-2" id="q-label">
              Pick a question
            </p>
            <div
              role="group"
              aria-labelledby="q-label"
              className="flex flex-col gap-2"
            >
              {scenarios.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  aria-pressed={sel === s.id}
                  onClick={() => choose(s.id)}
                  className={`min-h-[44px] w-full border px-4 py-2 text-left font-[inherit] text-[0.875rem] md:w-full md:py-3 ${
                    sel === s.id ? "border-blue bg-blue text-on-accent" : "border-line bg-transparent text-soft hover:border-blue hover:text-ink"
                  }`}
                >
                  <span className="font-bold">[{s.id}]</span> {scenarioLabels[s.id]}
                  <span className={`mt-1 hidden text-[0.8125rem] md:block ${sel === s.id ? "text-on-accent" : "text-muted"}`}>{s.question}</span>
                </button>
              ))}
            </div>
            <p className="label mt-4">{copy.ask.sortNote}</p>
          </div>

          <div className="md:order-1 md:col-span-8">
            <div className="flip">
              <div className="flip-inner" data-flipped={flipped}>
                <div className="flip-face" aria-hidden={flipped} inert={flipped}>
                  <TerminalFrame title="Query workspace">
                    <div className="min-h-[420px] px-4 py-4 text-[0.875rem]">
                      <p className="m-0 font-bold text-blue">Request</p>
                      <p className={`m-0 min-h-[3.3em] font-bold ${view.status === "typing" ? "caret" : ""}`}>{view.typed}</p>
                      <hr className="rule my-3" />
                      <p className="m-0 min-h-[1.65em]" aria-live="polite">
                        {statusLine}
                        {view.status === "done" && <span className="text-soft"> Successfully executed plan (1 steps).</span>}
                      </p>
                      {view.sql > 0 && (
                        <div className="mt-3">
                          <p className="m-0 font-bold text-blue">SQL</p>
                          <SqlBlock lines={sc.sql} shown={view.sql} extra={sc.additionalLines ? `${sc.additionalLines} additional lines` : undefined} />
                        </div>
                      )}
                      {view.rows > 0 && (
                        <div className="mt-4">
                          <div className="flex items-baseline justify-between gap-3">
                            <p className="m-0 font-bold text-blue">Results</p>
                            {done && (
                              <p className="m-0 text-[0.8125rem] text-muted">
                                {sc.totalRows} rows / {sc.columns.length} columns
                              </p>
                            )}
                          </div>
                          <ResultTable
                            id={sc.id}
                            columns={sc.columns}
                            numeric={sc.numeric}
                            rows={sc.rows.slice(0, view.rows)}
                            caption={`Results for question ${sc.id}`}
                          />
                          {done && sc.rowsNote && <p className="mt-2 text-[0.8125rem] text-amber">[{sc.rowsNote}]</p>}
                        </div>
                      )}
                    </div>
                  </TerminalFrame>
                </div>
                <div className="flip-face flip-back overflow-auto" aria-hidden={!flipped} inert={!flipped}>
                  <div className="term h-full">
                    <div className="term-bar">
                      <span>Real terminal</span>
                    </div>
                    <div className="p-2">
                      <ShotButton file={sc.screenshot} detail className="aspect-[4/3] md:aspect-auto" />
                      <p className="label m-2">{site.screenshotsNote}</p>
                    </div>
                  </div>
                </div>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
              <p className="label m-0">{site.replayLabel}</p>
              <button type="button" className="btn" aria-pressed={flipped} onClick={() => setFlipped((f) => !f)}>
                {flipped ? copy.ask.flipBack : copy.ask.flip}
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
