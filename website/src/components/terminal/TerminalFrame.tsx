import type { ReactNode } from "react";

export function TerminalFrame({
  title,
  right = "● Oracle 23 / demo",
  children,
  className = "",
  pink,
}: {
  title: string;
  right?: string;
  children: ReactNode;
  className?: string;
  pink?: boolean;
}) {
  return (
    <div className={`term ${className}`} style={pink ? { borderColor: "var(--color-pink)" } : undefined}>
      <div className="term-bar">
        <span>
          <span className="text-blue">UNSQL</span> / <span className="text-ink">{title}</span>
        </span>
        <span aria-hidden="true">{right}</span>
      </div>
      {children}
    </div>
  );
}
