import { copy } from "@/content/copy";
import { shots, shotByFile } from "@/content/screenshots";
import { viewer } from "@/lib/store";

// The part of approval.png that holds the card, in the capture's own pixels.
const CARD = { x: 162, y: 182, w: 1040, h: 428 };

export function GateSection() {
  const shot = shotByFile("approval.png");
  const c = copy.gate;
  return (
    <section id="the-gate" data-section="plan-and-build" aria-labelledby="gate-h" className="border-t border-line py-24 md:py-32">
      <div className="wrap">
        <h2 id="gate-h" className="h2 m-0">
          {c.heading}
        </h2>
        <p className="body mt-5">{c.intro}</p>
        <blockquote className="m-0 mt-6 max-w-[62ch] border-l-2 border-line pl-4 text-soft">{c.request}</blockquote>
        <div className="mt-12 grid gap-10 lg:grid-cols-12">
          <div className="min-w-0 border-t-2 border-mint pt-5 lg:col-span-4">
            <h3 className="m-0 text-[2rem] leading-tight">Plan</h3>
            <p className="mt-1 text-muted">{c.plan.policy}</p>
            <p className="mt-6 text-[1.25rem] font-bold text-mint">{c.plan.result}</p>
            <p className="mt-2 text-soft">{c.plan.why}</p>
            <code className="mt-6 block border border-line bg-panel p-4 text-[0.8125rem] text-muted line-through [overflow-wrap:anywhere]">
              UPDATE DAILY_SPECIALS SET IS_ACTIVE = 'N' …
            </code>
          </div>
          <div className="min-w-0 border-t-2 border-pink pt-5 lg:col-span-8">
            <h3 className="m-0 text-[2rem] leading-tight">Build</h3>
            <p className="mt-1 text-muted">{c.build.policy}</p>
            <p className="mt-6 text-[1.25rem] font-bold text-pink">{c.build.result}</p>
            <p className="mt-2 text-soft">{c.build.why}</p>
            <button
              type="button"
              className="relative mt-6 block w-full cursor-zoom-in overflow-hidden border border-line bg-bg p-0"
              style={{ aspectRatio: `${CARD.w} / ${CARD.h}` }}
              aria-label={`Open full screen: ${shot.title}`}
              onClick={(e) => viewer.open(shots.findIndex((s) => s.file === shot.file), e.currentTarget)}
            >
              <img
                src="/screenshots/approval.png"
                alt={shot.alt}
                width={shot.w}
                height={shot.h}
                loading="lazy"
                className="absolute block h-auto max-w-none"
                style={{ width: `${(shot.w / CARD.w) * 100}%`, left: `${(-CARD.x / CARD.w) * 100}%`, top: `${(-CARD.y / CARD.h) * 100}%` }}
              />
            </button>
            <p className="label mt-3">{c.build.caption}</p>
          </div>
        </div>
      </div>
    </section>
  );
}
