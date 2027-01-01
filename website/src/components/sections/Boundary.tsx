import { useEffect, useMemo, useRef, useState } from "react";
import { copy } from "@/content/copy";
import { gated, scenarios } from "@/content/scenarios";
import { useNearViewport } from "@/lib/hooks";
import { scrollToId, scrollToY, trackProgress } from "@/lib/scroll";
import { progress, useSite } from "@/lib/store";
import {
  GATE_DESCRIPTIONS,
  GATE_NAMES,
  SEGMENTS,
  captionFor,
  gateZ,
  sceneState,
  segmentIndexAt,
  type GateStatus,
} from "@/lib/timeline";
import { SqlBlock } from "../terminal/SqlBlock";
import { GateControls, useApproval } from "../terminal/ApprovalCard";
import { BoundaryScene } from "../three/BoundaryScene";
import { CanvasHost, frame } from "../three/CanvasHost";

const midP = (i: number) => (SEGMENTS[i].start + SEGMENTS[i].end) / 2;

/** Deny and token input, or the Plan refusal. Shares `decision` with the 9.5 card. */
function BoundaryControls({ seg, onDecided, idp }: { seg: number; onDecided?: () => void; idp: string }) {
  const mode = useSite((s) => s.mode);
  const decision = useSite((s) => s.decision);
  const decide = useSite((s) => s.decide);
  const reset = useSite((s) => s.resetDecision);
  const setMode = useSite((s) => s.setMode);
  const ctl = useApproval(decision, (d) => {
    decide(d);
    onDecided?.();
  });
  if (seg < 11) return null;
  if (mode === "plan") {
    return (
      <div className="border border-mint bg-bg p-4 text-[0.875rem]">
        <p className="m-0 font-bold text-mint">[REFUSED - READ-ONLY POLICY]</p>
        <p className="m-0 mt-2 text-soft">Plan applies a read-only policy. This program changes rows, so it stops at policy.</p>
        <button type="button" className="btn mt-3" onClick={() => setMode("build")}>
          Switch to Build
        </button>
      </div>
    );
  }
  if (seg < 13) return null;
  return (
    <div className="border border-pink bg-bg p-4">
      <p className="m-0 mb-3 text-[0.8125rem] font-bold text-pink">
        [APPROVAL REQUIRED] <span className="text-soft">{gated.risk}</span>
      </p>
      <GateControls ctl={ctl} idp={idp} compact />
      {decision !== "none" && (
        <button type="button" className="btn mt-3" onClick={reset}>
          Reset
        </button>
      )}
    </div>
  );
}

function statementFor(seg: number): { label: string; lines: string[]; tone: string } {
  if (seg === 0) return { label: "[QUESTION]", lines: [scenarios[0].question], tone: "tag-muted" };
  if (seg < 9) return { label: seg < 6 ? "[PROPOSED SQL · NOT RUN]" : "[SQL · RUNNING]", lines: scenarios[0].sql, tone: seg < 6 ? "tag-muted" : "tag-blue" };
  return { label: "[PROGRAM · NOT RUN]", lines: [...gated.sql], tone: "tag-amber" };
}

function Skip() {
  return (
    <a
      href="#after-boundary"
      onClick={(e) => {
        e.preventDefault();
        scrollToId("after-boundary", true);
      }}
      className="absolute left-4 top-16 z-30 pointer-events-none opacity-0 border border-blue bg-bg px-3 py-3 text-blue focus:pointer-events-auto focus:opacity-100"
    >
      {copy.boundary.skip}
    </a>
  );
}

function GateList() {
  return (
    <ol className="sr-only" aria-label="The seven checks">
      {GATE_DESCRIPTIONS.map((g) => (
        <li key={g.name}>
          {g.name}. {g.text}
        </li>
      ))}
    </ol>
  );
}

/* ---------- Tier C ---------- */

const STATUS_FILL: Record<GateStatus, string> = { idle: "#25364c", active: "#79afff", passed: "#3a5a8c", pink: "#f4a6ad" };
const PACKET_FILL = { blue: "#79afff", amber: "#f2c179", mint: "#8fd1ae" } as const;

function BoundaryFallback() {
  const [step, setStep] = useState(0);
  const mode = useSite((s) => s.mode);
  const decision = useSite((s) => s.decision);
  const decide = useSite((s) => s.decide);
  const reset = useSite((s) => s.resetDecision);
  const ctl = useApproval(decision, decide);
  const p = midP(step);
  const st = sceneState(p, decision, mode);
  const x = (z: number) => 30 + ((6 - z) / 42) * 700;
  const pk = st.packets[1].visible && p >= 0.58 ? st.packets[1] : st.packets[0];
  const pkVisible = p >= 0.52 ? st.packets[1].visible : st.packets[0].visible;
  const st2 = statementFor(step);
  const showControls = mode === "plan" ? step >= 11 : step >= 13;

  return (
    <div className="wrap py-24">
      <h2 className="h2 m-0">{copy.boundary.heading}</h2>
      <p className="body mt-4">{copy.boundary.intro}</p>
      <div className="term mt-8 p-4">
        <svg viewBox="0 0 780 185" className="h-auto w-full" role="img" aria-label={`Step ${step + 1} of ${SEGMENTS.length}: ${captionFor(p, decision, mode)}`}>
          <line x1="20" y1="120" x2="745" y2="120" stroke="#25364c" />
          {GATE_NAMES.map((n, i) => (
            <g key={n}>
              <rect x={x(gateZ(i)) - 3} y="20" width="6" height="100" fill={STATUS_FILL[st.gates[i]]} />
              {i === 3 && st.approvalParted && <rect x={x(gateZ(i)) - 5} y="55" width="10" height="30" fill="#000" />}
              <text className={i % 2 ? "gate-label gate-label-low" : "gate-label"} x={x(gateZ(i))} y="145" textAnchor="middle" fontSize="12" fill={st.gates[i] === "idle" ? "#8195ae" : STATUS_FILL[st.gates[i]]}>
                {n}
              </text>
            </g>
          ))}
          {pkVisible && (
            <rect x={x(pk.z) - 34} y="56" width="68" height="28" fill="#080d16" stroke={PACKET_FILL[pk.color]} strokeWidth="1" />
          )}
          {st.shardsActive &&
            [0, 1, 2, 3, 4, 5].map((k) => (
              <rect key={k} x={x(st.packets[1].z) - 30 + k * 11} y={96 + (k % 3) * 8} width="7" height="5" fill="#f2c179" opacity={0.6} />
            ))}
        </svg>
        <p className="m-0 mt-3 min-h-[2.2em] text-[1.125rem] font-bold" aria-live="polite">
          {captionFor(p, decision, mode)}
        </p>
        <p className="label m-0">
          Step {step + 1} of {SEGMENTS.length}
        </p>
        <div className="mt-3 flex flex-wrap gap-3">
          <button type="button" className="btn" disabled={step === 0} onClick={() => setStep((s) => Math.max(0, s - 1))}>
            Previous step
          </button>
          <button type="button" className="btn btn-primary" disabled={step === SEGMENTS.length - 1} onClick={() => setStep((s) => Math.min(SEGMENTS.length - 1, s + 1))}>
            Next step
          </button>
        </div>
      </div>
      <div className="mt-6 grid gap-6 md:grid-cols-2">
        <div>
          <p className={`tag ${st2.tone} m-0`}>{st2.label}</p>
          <SqlBlock lines={st2.lines} label="Current statement" plain={step === 0} />
        </div>
        <div>
          {showControls && mode === "build" && (
            <div className="border border-pink p-4">
              <p className="m-0 mb-3 text-[0.8125rem] font-bold text-pink">[APPROVAL REQUIRED] {gated.risk}</p>
              <GateControls ctl={ctl} idp="fb" />
              {decision !== "none" && (
                <button type="button" className="btn mt-3" onClick={reset}>
                  Reset
                </button>
              )}
            </div>
          )}
          {showControls && mode === "plan" && <BoundaryControls seg={step} idp="fbp" />}
        </div>
      </div>
      <ol className="mt-8 grid list-decimal gap-2 pl-6 text-[0.875rem] text-soft">
        {GATE_DESCRIPTIONS.map((g) => (
          <li key={g.name}>
            <strong className="text-ink">{g.name}.</strong> {g.text}
          </li>
        ))}
      </ol>
      <div id="after-boundary" />
    </div>
  );
}

/* ---------- Tier A and B ---------- */

function Stage({ tier, live }: { tier: "A" | "B"; live: boolean }) {
  const setTier = useSite((s) => s.setTier);
  const mode = useSite((s) => s.mode);
  const decision = useSite((s) => s.decision);
  const [seg, setSeg] = useState(0);
  const outer = useRef<HTMLElement>(null);

  useEffect(() => {
    const el = outer.current;
    if (!el) return;
    return trackProgress(el, progress.boundary, (p) => {
      setSeg(segmentIndexAt(p));
      frame.invalidate();
    });
  }, []);

  const caption = useMemo(() => captionFor(midP(seg), decision, mode), [seg, decision, mode]);
  const st = statementFor(seg);
  const B = tier === "B";

  const afterDecide = () => {
    const el = outer.current;
    if (!el || progress.boundary.current >= 0.9) return;
    const top = el.getBoundingClientRect().top + window.scrollY;
    scrollToY(top + (el.offsetHeight - window.innerHeight) * 0.94);
  };

  return (
    <section
      id="the-boundary"
      data-theme="dark"
      data-section="boundary"
      ref={outer}
      aria-labelledby="boundary-h"
      className="relative border-t border-blue"
      style={{ height: B ? "450svh" : "700svh" }}
    >
      <Skip />
      <GateList />
      <div className={`stage ${B ? "flex flex-col" : ""}`}>
        <div className={B ? "relative min-h-0 flex-1" : "absolute inset-0"}>
          {live && (
            <CanvasHost
              tier={tier}
              fov={B ? 52 : 38}
              position={[3.4, 1.7, 12]}
              onFail={() => setTier("C")}
              className="absolute inset-0"
            >
              <BoundaryScene tier={tier} />
            </CanvasHost>
          )}
          <div className="wrap pointer-events-none absolute inset-x-0 top-0 pt-[72px]">
            <h2 id="boundary-h" className="m-0 mt-1 max-w-[22ch] text-[clamp(1.375rem,3.2vw,2.5rem)] font-bold leading-[1.1] tracking-[-0.03em]">
              {copy.boundary.heading}
            </h2>
          </div>
          {!B && (
            <div className="wrap pointer-events-none absolute inset-x-0 bottom-4 flex items-end justify-between gap-8">
              <div className="max-w-[min(60ch,100%)]">
                <p className="head m-0 text-[clamp(1.5rem,3.6vw,3rem)] font-bold leading-[1.1] tracking-[-0.03em]" aria-live="polite">
                  {caption}
                </p>
                <div className="mt-4 flex gap-[3px]" aria-hidden="true">
                  {SEGMENTS.map((s, i) => (
                    <span key={s.id} className={`h-[3px] w-5 ${i <= seg ? (i >= 11 ? "bg-pink" : "bg-blue") : "bg-line"}`} />
                  ))}
                </div>
                <div className="pointer-events-auto mt-2 flex flex-wrap gap-x-1" role="group" aria-label="Jump to a check">
                  {CHECKS.map(([name, at], i) => {
                    const on = (seg >= 2 && seg <= 8 && seg - 2 === i) || (seg >= 10 && seg <= 13 && seg - 10 === i) || (seg === 14 && i === 3);
                    return (
                      <button
                        key={name}
                        type="button"
                        aria-current={on ? "step" : undefined}
                        onClick={() => {
                          const el = outer.current;
                          if (el) scrollToY(el.getBoundingClientRect().top + window.scrollY + at * (el.offsetHeight - window.innerHeight));
                        }}
                        className={`label min-h-[36px] cursor-pointer border-0 border-b-2 bg-transparent px-2 hover:text-ink ${on ? "border-blue text-ink" : "border-transparent text-muted"}`}
                      >
                        {name}
                      </button>
                    );
                  })}
                </div>
              </div>
              <div className="pointer-events-auto w-[min(420px,40vw)]">
                <div className="mb-3 term p-3">
                  <p className={`tag ${st.tone} m-0 mb-1`}>{st.label}</p>
                  <div className="pointer-events-auto max-h-[34svh] overflow-y-auto">
                    <SqlBlock lines={st.lines.slice(0, 6)} numbered={false} label="Current statement" plain={seg === 0} />
                  </div>
                </div>
                <BoundaryControls seg={seg} onDecided={afterDecide} idp="stage" />
              </div>
            </div>
          )}
        </div>
        {B && (
          <div className="sheet px-5 pb-3 pt-4">
            <p className="head m-0 text-[1.25rem] font-bold leading-tight" aria-live="polite">
              {caption}
            </p>
            <div className="mt-3 flex gap-[2px]" aria-hidden="true">
              {SEGMENTS.map((s, i) => (
                <span key={s.id} className={`h-[3px] flex-1 ${i <= seg ? (i >= 11 ? "bg-pink" : "bg-blue") : "bg-line"}`} />
              ))}
            </div>
            <div className="mt-3 max-h-[34svh] overflow-y-auto">
              <BoundaryControls seg={seg} onDecided={afterDecide} idp="sheet" />
            </div>
          </div>
        )}
      </div>
      <div id="after-boundary" className="absolute bottom-0" />
    </section>
  );
}

const CHECKS: [string, number][] = [
  ["parse", 0.135], ["classify", 0.185], ["policy", 0.235], ["approval", 0.285], ["execute", 0.345], ["verify", 0.415], ["audit", 0.485],
];

export function Boundary() {
  const tier = useSite((s) => s.tier);
  const holder = useRef<HTMLDivElement>(null);
  const near = useNearViewport(holder, "120%");
  if (tier === "C")
    return (
      <section id="the-boundary" data-theme="dark" data-section="boundary" aria-labelledby="boundary-fb" className="border-t border-blue">
        <h2 id="boundary-fb" className="sr-only">
          {copy.boundary.heading}
        </h2>
        <BoundaryFallback />
      </section>
    );
  // Only one WebGL context at a time: the stage mounts its canvas while it is near the viewport.
  return (
    <div ref={holder}>
      <Stage tier={tier} live={near} />
    </div>
  );
}
