import { useEffect, useReducer, useRef } from "react";
import { gated } from "@/content/scenarios";
import { approvalReducer, initialApproval, tokenMatches, type ApprovalAction } from "@/lib/approval";
import type { Decision } from "@/lib/timeline";

export function useApproval(decision: Decision, onDecide: (d: "approved" | "denied") => void) {
  const [s, dispatch] = useReducer(approvalReducer, initialApproval);
  useEffect(() => {
    if (decision === "none") dispatch({ type: "reset" });
  }, [decision]);
  const act = (a: ApprovalAction) => {
    if (decision !== "none") return;
    const next = approvalReducer(s, a);
    dispatch(a);
    if (next.decision === "approved" || next.decision === "denied") onDecide(next.decision);
  };
  return { s, act, enabled: tokenMatches(s.token), decided: decision !== "none" };
}
export type ApprovalCtl = ReturnType<typeof useApproval>;

/** Token field, Deny and Approve. Tab moves, Enter confirms, Escape denies. */
export function GateControls({ ctl, idp, compact }: { ctl: ApprovalCtl; idp: string; compact?: boolean }) {
  const { s, act, enabled, decided } = ctl;
  const input = useRef<HTMLInputElement>(null);
  return (
    <div
      onKeyDown={(e) => {
        if (e.key === "Escape" && !decided) {
          e.preventDefault();
          act({ type: "escape" });
        }
      }}
    >
      <p className="m-0 text-[0.875rem]">
        <span className="font-bold text-amber">Confirmation Token Required: "{gated.token}"</span>
      </p>
      <label htmlFor={`${idp}-token`} className="mt-2 flex flex-wrap items-center gap-x-2 text-[0.875rem] text-soft">
        <span>Token:</span>
        <input
          id={`${idp}-token`}
          ref={input}
          value={s.token}
          disabled={decided}
          onChange={(e) => act({ type: "token", value: e.target.value })}
          onFocus={() => {
            // keep the buttons visible when a mobile keyboard opens
            window.setTimeout(() => input.current?.scrollIntoView({ block: "center", behavior: "smooth" }), 300);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              act({ type: "confirm" });
            }
          }}
          placeholder="Type the token"
          autoComplete="off"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          aria-describedby={`${idp}-hint`}
          className="min-h-[44px] min-w-0 flex-1 border border-line bg-bg px-3 font-[inherit] text-[0.875rem] text-ink placeholder:text-muted"
        />
      </label>
      <p id={`${idp}-hint`} className="m-0 mt-1 text-[0.75rem] text-muted">
        {enabled ? "Token matches. Tab to Approve, or choose Deny." : "Exact match, case-sensitive. Approve stays disabled until it matches."}
      </p>
      <div className={`mt-3 flex flex-wrap items-center gap-3 ${compact ? "" : ""}`}>
        <button
          type="button"
          className={`btn btn-pink ${s.selected === "deny" && !decided ? "bg-[var(--color-panel)]" : ""}`}
          disabled={decided}
          aria-pressed={s.selected === "deny"}
          onFocus={() => act({ type: "select", value: "deny" })}
          onClick={() => {
            act({ type: "decide", value: "deny" });
          }}
        >
          {s.selected === "deny" && !decided ? ">> [ DENY ] <<" : "[ Deny ]"}
        </button>
        <button
          type="button"
          className="btn"
          disabled={!enabled || decided}
          aria-disabled={!enabled || decided}
          aria-pressed={s.selected === "approve"}
          onFocus={() => act({ type: "select", value: "approve" })}
          onClick={() => {
            if (enabled) act({ type: "decide", value: "approve" });
          }}
        >
          {s.selected === "approve" && !decided ? ">> [ APPROVE ] <<" : "[ Approve ]"}
        </button>
      </div>
      <p className="m-0 mt-2 text-[0.75rem] text-muted [@media(pointer:coarse)]:hidden">Tab Choose · Enter Confirm · Esc Deny</p>
    </div>
  );
}

export function ApprovalCard({
  ctl,
  idp,
  mark,
}: {
  ctl: ApprovalCtl;
  idp: string;
  mark?: { kind: "strike" | "run"; upTo: number };
}) {
  return (
    <div className="border border-pink bg-panel p-4 text-[0.875rem] sm:p-5" role="group" aria-label="Approval required">
      <p className="m-0 font-bold text-pink">[APPROVAL REQUIRED - HUMAN OPERATOR GATE]</p>
      <div className="mt-4 grid grid-cols-1 gap-x-4 sm:grid-cols-[auto_1fr]">
        <span className="font-bold text-ink">Action:</span>
        <span className="min-w-0 whitespace-pre-wrap break-words font-bold">
          {gated.sql.map((l, i) => {
            const m = mark && i < mark.upTo;
            return (
              <span key={i} className={`block ${m ? (mark!.kind === "strike" ? "sql-struck" : "sql-run") : ""}`}>
                {l}
              </span>
            );
          })}
        </span>
        <span className="font-bold text-amber">Risk:</span>
        <span className="font-bold text-amber">{gated.risk}</span>
        <span className="text-soft">Targets:</span>
        <span className="text-ink">{gated.target}</span>
        <span className="text-amber">Undo / Rollback:</span>
        <span className="text-amber">
          {gated.undo} ({gated.undoReason})
        </span>
        <span className="text-soft">Verify:</span>
        <span className="text-ink">{gated.verify}</span>
      </div>
      <div className="mt-4">
        <GateControls ctl={ctl} idp={idp} />
      </div>
    </div>
  );
}
