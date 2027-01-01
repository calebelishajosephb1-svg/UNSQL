import type { Decision } from "./timeline";

export const CONFIRMATION_TOKEN = "DAILY_SPECIALS";

export interface ApprovalState {
  selected: "deny" | "approve";
  token: string;
  decision: Decision;
}

export type ApprovalAction =
  | { type: "token"; value: string }
  | { type: "select"; value: "deny" | "approve" }
  | { type: "confirm" }
  | { type: "decide"; value: "deny" | "approve" }
  | { type: "escape" }
  | { type: "reset" };

export const initialApproval: ApprovalState = { selected: "deny", token: "", decision: "none" };

/** Token match is exact and case-sensitive. */
export const tokenMatches = (t: string) => t === CONFIRMATION_TOKEN;

export function approvalReducer(s: ApprovalState, a: ApprovalAction): ApprovalState {
  if (a.type === "reset") return initialApproval;
  if (s.decision !== "none") return s;
  switch (a.type) {
    case "token": {
      const next = { ...s, token: a.value };
      // Approve cannot stay selected once the token no longer matches.
      if (!tokenMatches(a.value) && s.selected === "approve") next.selected = "deny";
      return next;
    }
    case "select":
      if (a.value === "approve" && !tokenMatches(s.token)) return s;
      return { ...s, selected: a.value };
    case "confirm":
      if (s.selected === "deny") return { ...s, decision: "denied" };
      return tokenMatches(s.token) ? { ...s, decision: "approved" } : s;
    case "decide":
      if (a.value === "deny") return { ...s, selected: "deny", decision: "denied" };
      return tokenMatches(s.token) ? { ...s, selected: "approve", decision: "approved" } : s;
    case "escape":
      return { ...s, selected: "deny", decision: "denied" };
    default:
      return s;
  }
}
