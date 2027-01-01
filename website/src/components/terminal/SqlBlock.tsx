import { tokenize } from "@/lib/sqlHighlight";

export interface SqlMark {
  kind: "strike" | "run";
  /** number of lines marked so far */
  upTo: number;
}

export function SqlBlock({
  lines,
  shown = lines.length,
  mark,
  numbered = true,
  extra,
  label = "SQL",
  plain,
}: {
  plain?: boolean;
  lines: string[];
  shown?: number;
  mark?: SqlMark;
  numbered?: boolean;
  extra?: string;
  label?: string;
}) {
  return (
    <div role="group" aria-label={label} className="border-y border-line bg-[var(--color-panel)] px-3 py-2">
      {lines.slice(0, shown).map((l, i) => {
        const marked = mark && i < mark.upTo;
        const cls = marked ? (mark!.kind === "strike" ? "sql-struck" : "sql-run") : "";
        return (
          <div key={i} className={`sql-line ${cls}`}>
            {numbered && <span className="sql-ln">{String(i + 1).padStart(2, "0")}</span>}
            <code className="min-w-0">
              {(plain ? [{ k: "txt" as const, v: l }] : tokenize(l)).map((t, j) => (
                <span key={j} className={`sql-${t.k}`}>
                  {t.v}
                </span>
              ))}
            </code>
          </div>
        );
      })}
      {extra && shown >= lines.length && <div className="sql-line text-muted">{extra}</div>}
    </div>
  );
}
