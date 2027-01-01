import { useCallback, useEffect, useRef, useState } from "react";

export function useCopy() {
  const [copied, setCopied] = useState<string | null>(null);
  const t = useRef<number>(0);
  useEffect(() => () => window.clearTimeout(t.current), []);
  const copy = useCallback(async (text: string, key: string) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand("copy");
      } catch {
        /* nothing else to try */
      }
      ta.remove();
    }
    setCopied(key);
    window.clearTimeout(t.current);
    t.current = window.setTimeout(() => setCopied(null), 1600);
  }, []);
  return { copied, copy };
}

export function CopyButton({
  text,
  k,
  label = "Copy",
  disabled,
  state,
}: {
  text: string;
  k: string;
  label?: string;
  disabled?: boolean;
  state: ReturnType<typeof useCopy>;
}) {
  const done = state.copied === k;
  return (
    <button
      type="button"
      className="btn"
      style={{ minHeight: 44, padding: "0 12px", fontSize: "0.8125rem" }}
      disabled={disabled}
      aria-label={disabled ? `${label} (not available yet)` : `${label}: ${text.slice(0, 40)}`}
      onClick={() => state.copy(text, k)}
    >
      {done ? "[copied]" : label}
    </button>
  );
}

/** Commands with per-line copy and Copy all. */
export function CopyBlock({ lines, id }: { lines: string[]; id: string }) {
  const state = useCopy();
  return (
    <div className="term">
      <ul className="m-0 list-none p-0">
        {lines.map((l, i) => (
          <li key={i} className="flex items-center justify-between gap-3 border-b border-line px-4 py-1 last:border-b-0">
            <code className="min-w-0 whitespace-pre-wrap py-2 [overflow-wrap:anywhere] text-[0.8125rem] text-ink">
              <span className="select-none text-muted">$ </span>
              {l}
            </code>
            <CopyButton text={l} k={`${id}-${i}`} state={state} label="Copy" />
          </li>
        ))}
      </ul>
      <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-2">
        <span className="label" aria-live="polite">
          {state.copied ? "Copied to clipboard." : `${lines.length} lines`}
        </span>
        <CopyButton text={lines.join("\n")} k={`${id}-all`} state={state} label="Copy all" />
      </div>
    </div>
  );
}
