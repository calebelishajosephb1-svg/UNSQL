import { describe, expect, it } from "vitest";
import { approvalReducer as r, initialApproval as s0, tokenMatches } from "@/lib/approval";

describe("approval state machine", () => {
  it("starts with Deny selected and no decision", () => {
    expect(s0).toEqual({ selected: "deny", token: "", decision: "none" });
  });
  it("token is exact and case-sensitive", () => {
    expect(tokenMatches("DAILY_SPECIALS")).toBe(true);
    expect(tokenMatches("daily_specials")).toBe(false);
    expect(tokenMatches("DAILY_SPECIALS ")).toBe(false);
  });
  it("Approve cannot be selected or confirmed with a wrong token", () => {
    let s = r(s0, { type: "token", value: "DAILY_SPECIAL" });
    s = r(s, { type: "select", value: "approve" });
    expect(s.selected).toBe("deny");
    s = r({ ...s, selected: "approve" }, { type: "confirm" });
    expect(s.decision).toBe("none");
  });
  it("approves with the right token", () => {
    let s = r(s0, { type: "token", value: "DAILY_SPECIALS" });
    s = r(s, { type: "select", value: "approve" });
    s = r(s, { type: "confirm" });
    expect(s.decision).toBe("approved");
  });
  it("Enter on the default selection denies", () => {
    expect(r(s0, { type: "confirm" }).decision).toBe("denied");
  });
  it("clicking Approve with a wrong token does nothing; with the right token it approves", () => {
    expect(r(s0, { type: "decide", value: "approve" }).decision).toBe("none");
    const ok = r(r(s0, { type: "token", value: "DAILY_SPECIALS" }), { type: "decide", value: "approve" });
    expect(ok.decision).toBe("approved");
  });
  it("Escape denies", () => {
    expect(r(r(s0, { type: "token", value: "DAILY_SPECIALS" }), { type: "escape" }).decision).toBe("denied");
  });
  it("a decision is final until reset", () => {
    const d = r(s0, { type: "escape" });
    expect(r(d, { type: "token", value: "x" })).toBe(d);
    expect(r(d, { type: "reset" })).toEqual(s0);
  });
  it("editing the token back to wrong drops the Approve selection", () => {
    let s = r(s0, { type: "token", value: "DAILY_SPECIALS" });
    s = r(s, { type: "select", value: "approve" });
    s = r(s, { type: "token", value: "DAILY_SPECIAL" });
    expect(s.selected).toBe("deny");
  });
});
