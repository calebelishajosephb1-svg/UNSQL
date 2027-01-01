import { useMemo, useRef, useState } from "react";
import type { Cell } from "@/content/scenarios";
import { useCopy, CopyButton } from "./CopyBlock";

interface Props {
  id: string;
  columns: string[];
  numeric: boolean[];
  rows: Cell[][];
  caption: string;
}

const cmp = (a: Cell, b: Cell) => (typeof a === "number" && typeof b === "number" ? a - b : String(a).localeCompare(String(b)));

/** Sortable, keyboard-browsable result grid with a row inspector. Sorting is a website feature. */
export function ResultTable({ id, columns, numeric, rows, caption }: Props) {
  const [sort, setSort] = useState<{ col: number; dir: 1 | -1 } | null>(null);
  const [inspect, setInspect] = useState<number | null>(null);
  const refs = useRef<(HTMLTableRowElement | null)[]>([]);
  const copy = useCopy();

  const view = useMemo(() => {
    const idx = rows.map((_, i) => i);
    if (sort) idx.sort((a, b) => cmp(rows[a][sort.col], rows[b][sort.col]) * sort.dir || a - b);
    return idx;
  }, [rows, sort]);

  const toggle = (col: number) =>
    setSort((s) => (s?.col === col ? (s.dir === 1 ? { col, dir: -1 } : null) : { col, dir: 1 }));

  const onKey = (e: React.KeyboardEvent, pos: number) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      refs.current[Math.min(view.length - 1, pos + 1)]?.focus();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      refs.current[Math.max(0, pos - 1)]?.focus();
    } else if (e.key === "Home") {
      e.preventDefault();
      refs.current[0]?.focus();
    } else if (e.key === "End") {
      e.preventDefault();
      refs.current[view.length - 1]?.focus();
    } else if (e.key === "Enter") {
      e.preventDefault();
      setInspect(view[pos]);
    } else if (e.key === "Escape" && inspect !== null) {
      e.preventDefault();
      const at = view.indexOf(inspect);
      setInspect(null);
      refs.current[at]?.focus();
    }
  };

  const json = (r: Cell[]) =>
    JSON.stringify(Object.fromEntries(columns.map((c, i) => [c, r[i]])), null, 2);

  return (
    <div>
      <div className="overflow-x-auto">
        <table className="rt" aria-label={caption}>
          <thead>
            <tr>
              {columns.map((c, i) => (
                <th
                  key={c}
                  scope="col"
                  className={numeric[i] ? "num" : ""}
                  aria-sort={sort?.col === i ? (sort.dir === 1 ? "ascending" : "descending") : "none"}
                >
                  <button type="button" onClick={() => toggle(i)} aria-label={`Sort by ${c}`}>
                    {c}
                    {sort?.col === i ? (sort.dir === 1 ? " ▲" : " ▼") : ""}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {view.map((ri, pos) => (
              <tr
                key={`${id}-${ri}`}
                ref={(el) => {
                  refs.current[pos] = el;
                }}
                tabIndex={pos === 0 ? 0 : -1}
                className="rt-row-in"
                aria-selected={inspect === ri}
                onKeyDown={(e) => onKey(e, pos)}
                onClick={() => setInspect(ri)}
                onFocus={(e) => {
                  // roving tabindex
                  refs.current.forEach((r) => r && (r.tabIndex = -1));
                  e.currentTarget.tabIndex = 0;
                }}
              >
                {rows[ri].map((v, ci) => (
                  <td key={ci} data-label={columns[ci]} className={numeric[ci] ? "num" : ""}>
                    {String(v)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="label mt-2">
        Up and Down browse rows. Enter inspects a row. Click a column name to sort. Sorting is a website feature.
      </p>
      {inspect !== null && (
        <div className="mt-3 border border-line bg-bg p-3" role="region" aria-label="Row inspector">
          <div className="mb-2 flex items-center justify-between gap-3">
            <span className="tag tag-blue">[ROW {inspect + 1}]</span>
            <span className="flex gap-2">
              <CopyButton text={json(rows[inspect])} k={`${id}-json`} state={copy} label="Copy JSON" />
              <button
                type="button"
                className="btn"
                style={{ fontSize: "0.8125rem" }}
                onClick={() => {
                  const at = view.indexOf(inspect);
                  setInspect(null);
                  refs.current[at]?.focus();
                }}
              >
                Close
              </button>
            </span>
          </div>
          <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-4 text-[0.8125rem]">
            {columns.map((c, i) => (
              <div key={c} className="contents">
                <dt className="text-muted">{c}</dt>
                <dd className="m-0 text-ink">{String(rows[inspect][i])}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </div>
  );
}
