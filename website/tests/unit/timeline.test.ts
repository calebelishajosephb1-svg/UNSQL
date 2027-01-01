import { describe, expect, it } from "vitest";
import { SEGMENTS, captionFor, gateZ, sceneState, segmentIndexAt } from "@/lib/timeline";

describe("timeline", () => {
  it("covers 0 to 1 without gaps or overlaps", () => {
    expect(SEGMENTS[0].start).toBe(0);
    expect(SEGMENTS[SEGMENTS.length - 1].end).toBe(1);
    for (let i = 1; i < SEGMENTS.length; i++) expect(SEGMENTS[i].start).toBeCloseTo(SEGMENTS[i - 1].end, 10);
    for (const s of SEGMENTS) expect(s.end).toBeGreaterThan(s.start);
  });
  it("finds exactly one segment for any p", () => {
    for (let p = 0; p <= 1; p += 0.0037) {
      const i = segmentIndexAt(p);
      expect(p).toBeGreaterThanOrEqual(SEGMENTS[i].start - 1e-9);
      expect(p).toBeLessThanOrEqual(SEGMENTS[i].end + 1e-9);
    }
  });
  it("places gates on the z axis", () => {
    expect(gateZ(3)).toBe(-18);
    expect(gateZ(6)).toBe(-36);
  });
  it("is a pure function: same inputs, same frame, any order", () => {
    const a = sceneState(0.8, "none", "build");
    sceneState(0.2, "approved", "build");
    expect(sceneState(0.8, "none", "build")).toEqual(a);
  });
  it("halts at approval and turns the gate pink", () => {
    const s = sceneState(0.85, "none", "build");
    expect(s.gates[3]).toBe("pink");
    expect(s.packets[1].z).toBeCloseTo(-17.23, 2);
    expect(s.halted).toBe(true);
  });
  it("resolves by decision", () => {
    expect(sceneState(0.97, "none", "build").packets[1].z).toBeCloseTo(-17.23, 2);
    const d = sceneState(0.97, "denied", "build");
    expect(d.shardsActive).toBe(true);
    expect(d.packets[1].visible).toBe(false);
    expect(d.gates[3]).toBe("pink");
    const a = sceneState(1, "approved", "build");
    expect(a.approvalParted).toBe(true);
    expect(a.packets[1].z).toBeCloseTo(-36, 3);
    expect(a.packets[1].color).toBe("mint");
  });
  it("refuses the program in Plan mode", () => {
    const s = sceneState(0.9, "approved", "plan");
    expect(s.refused).toBe(true);
    expect(s.gates[2]).toBe("pink");
    expect(s.approvalParted).toBe(false);
    expect(captionFor(0.9, "none", "plan")).toMatch(/read-only/);
  });
  it("first packet reaches the audit gate and turns mint", () => {
    const s = sceneState(0.5, "none", "build");
    expect(s.packets[0].z).toBeCloseTo(-36, 1);
    expect(s.packets[0].color).toBe("mint");
  });
  it("has the spec captions", () => {
    expect(captionFor(0.03, "none", "build")).toBe("A question goes in.");
    expect(captionFor(0.8, "none", "build")).toBe("It waits.");
    expect(captionFor(0.95, "denied", "build")).toBe("Denied. Nothing ran.");
    expect(captionFor(0.95, "approved", "build")).toBe("Approved by you. Then verified and recorded.");
  });
});
