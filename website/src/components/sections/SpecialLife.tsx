import { useEffect, useState } from "react";
import { copy } from "@/content/copy";
import { specialColumns, specialSteps } from "@/content/scenarios";
import { shotByFile, shots } from "@/content/screenshots";
import { viewer } from "@/lib/store";
import { ShotImage } from "../Shot";
import { SqlBlock } from "../terminal/SqlBlock";

/** The daily_specials table. Everything shown derives from `step`, so scrolling back restores each state exactly. */
function SpecialTable({ step }: { step: number }) {
  const s = specialSteps[step];
  const target = s.table.row?.price ?? (step === 3 ? 15 : 16);
  const [shown, setShown] = useState(target);
  const [collapsed, setCollapsed] = useState(false);

  // price rolls like a counter
  useEffect(() => {
    if (shown === target) return;
    const dir = target > shown ? 1 : -1;
    const t = window.setInterval(() => {
      setShown((v) => {
        const n = Math.round((v + dir * 0.25) * 100) / 100;
        if ((dir > 0 && n >= target) || (dir < 0 && n <= target)) {
          window.clearInterval(t);
          return target;
        }
        return n;
      });
    }, 45);
    return () => window.clearInterval(t);
  }, [target, shown]);

  // struck out, then the row collapses
  useEffect(() => {
    if (!s.table.struck) {
      setCollapsed(false);
      return;
    }
    const t = window.setTimeout(() => setCollapsed(true), 700);
    return () => window.clearTimeout(t);
  }, [s.table.struck]);

  const rowVisible = step >= 1 && !(step === 3 && collapsed);
  const count = step >= 1 && step < 3 ? 1 : 0;
  return (
    <div className="term">
      <div className="term-bar">
        <span>
          <span className="text-blue">TABLE</span> daily_specials
        </span>
        <span aria-live="polite">
          {count} {count === 1 ? "row" : "rows"}
        </span>
      </div>
      <div className="overflow-x-auto px-4 py-3">
        <table className="rt" aria-label="daily_specials table at this step">
          <thead>
            <tr>
              {specialColumns.map((c, i) => (
                <th key={c} scope="col" className={i === 1 ? "num" : ""}>
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rowVisible && (
              <tr
                className={`rt-row-in ${step === 3 ? "sql-struck" : ""}`}
                style={step === 3 ? { opacity: 0.7 } : undefined}
              >
                <td data-label="item_id">4</td>
                <td data-label="special_price" className="num">
                  {Number.isInteger(shown) ? shown : shown.toFixed(2)}
                </td>
                <td data-label="start_date" className="text-muted">
                  not shown
                </td>
                <td data-label="end_date" className="text-muted">
                  not shown
                </td>
                <td data-label="is_active">Y</td>
              </tr>
            )}
          </tbody>
        </table>
        {!rowVisible && <p className="m-0 py-2 text-[0.8125rem] text-muted">{step === 0 ? "No rows yet." : "The table is empty."}</p>}
      </div>
      <p className="m-0 border-t border-line px-4 py-2 text-[0.75rem] text-muted">
        Item 4 is Grilled Salmon, from the request text. The recordings do not show the dates.
      </p>
    </div>
  );
}

function Rail({ step, onPick }: { step: number; onPick: (i: number) => void }) {
  return (
    <ol className="m-0 flex list-none gap-2 p-0" aria-label="Steps">
      {specialSteps.map((s, i) => (
        <li key={s.n} className="flex-1">
          <button
            type="button"
            onClick={() => onPick(i)}
            aria-current={step === i ? "step" : undefined}
            className={`min-h-[44px] w-full border px-2 py-2 text-left font-[inherit] text-[0.8125rem] ${
              step === i ? "border-blue bg-blue text-on-accent" : i < step ? "border-line text-soft hover:border-blue" : "border-line text-muted hover:border-blue hover:text-ink"
            }`}
          >
            <span className="font-bold">{s.n}</span> {s.label}
          </button>
        </li>
      ))}
    </ol>
  );
}

function StepDetail({ step }: { step: number }) {
  const s = specialSteps[step];
  return (
    <div>
      <p className="m-0 text-[0.875rem] font-bold text-ink">{s.request}</p>
      <div className="mt-2">
        <SqlBlock lines={s.sql} label={`SQL for step ${s.n}`} />
      </div>
      <p className="m-0 mt-2 text-[0.8125rem]">
        <span className="tag tag-mint">[SUCCESS]</span> <span className="text-soft">{s.outcome}</span>
      </p>
      {s.check && (
        <p className="m-0 mt-1 text-[0.8125rem] text-soft">
          Check query returns {s.check.columns[0]} = {String(s.check.rows[0][0])}.
        </p>
      )}
      <p className="m-0 mt-3 text-soft">{s.caption}</p>
    </div>
  );
}

export function SpecialLife() {
  const [step, setStep] = useState(0);
  const file = specialSteps[step].screenshot;
  return (
    <section id="life" data-section="life" aria-labelledby="life-h" className="border-t border-line py-24">
      <div className="wrap grid items-start gap-8 lg:grid-cols-12">
        <div className="lg:col-span-5">
          <h2 id="life-h" className="h2 m-0">
            {copy.life.heading}
          </h2>
          <p className="body mt-4 text-[0.9375rem]">{copy.life.intro}</p>
          <div className="mt-6">
            <Rail step={step} onPick={setStep} />
          </div>
          <div className="mt-4">
            <SpecialTable step={step} />
          </div>
        </div>
        <div className="lg:col-span-7">
          <div className="relative border border-line bg-bg">
            {specialSteps.map((s, i) => (
              <div key={s.n} className={`fade-step ${i === 0 ? "relative" : "absolute inset-0"}`} style={{ opacity: step === i ? 1 : 0 }} aria-hidden={step !== i}>
                <ShotImage shot={shotByFile(s.screenshot)} eager={i === 0} />
              </div>
            ))}
            <button
              type="button"
              className="absolute inset-0 cursor-zoom-in border-0 bg-transparent"
              aria-label={`Open full screen: ${shotByFile(file).title}`}
              onClick={(e) => viewer.open(shots.findIndex((x) => x.file === file), e.currentTarget)}
            />
          </div>
          <div className="mt-4 min-h-[13rem]" aria-live="polite">
            <StepDetail step={step} />
          </div>
        </div>
      </div>
    </section>
  );
}
