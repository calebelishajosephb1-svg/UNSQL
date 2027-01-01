import { describe, expect, it } from "vitest";
import { selectTier } from "@/lib/capability";

const base = { webgl2: true, finePointer: true, width: 1440, reducedMotion: false, saveData: false };
describe("tier selection", () => {
  it("A for desktop with WebGL2", () => expect(selectTier(base)).toBe("A"));
  it("B for touch or small screens", () => {
    expect(selectTier({ ...base, finePointer: false })).toBe("B");
    expect(selectTier({ ...base, width: 800 })).toBe("B");
  });
  it("C without WebGL2, with reduced motion, Save-Data, lost context or slowness", () => {
    expect(selectTier({ ...base, webgl2: false })).toBe("C");
    expect(selectTier({ ...base, reducedMotion: true })).toBe("C");
    expect(selectTier({ ...base, saveData: true })).toBe("C");
    expect(selectTier({ ...base, contextLost: true })).toBe("C");
    expect(selectTier({ ...base, slow: true })).toBe("C");
  });
});
