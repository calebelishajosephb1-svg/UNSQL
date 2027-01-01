import { describe, expect, it } from "vitest";
import { gated, scenarios, specialSteps } from "@/content/scenarios";

const by = (id: string) => scenarios.find((s) => s.id === id)!;

describe("scenario values match the screenshots", () => {
  it("A: restaurants", () => {
    const a = by("A");
    expect(a.rows).toEqual([
      [1, "Bay Table", 12, 1045.68],
      [3, "Spice Harbor", 10, 903.76],
      [2, "Olive Yard", 10, 603.72],
    ]);
    expect(a.sql).toHaveLength(6);
    expect(a.sql[3]).toBe("WHERE o.status = 'completed'");
  });
  it("B: top dishes with four additional lines", () => {
    const b = by("B");
    expect(b.rows.map((r) => [r[0], r[1], r[2], r[3]])).toEqual([
      ["Bay Table", "Mushroom Risotto", 6, 162],
      ["Bay Table", "Fish Tacos", 6, 150],
      ["Spice Harbor", "Butter Chicken", 6, 144],
      ["Bay Table", "Grilled Salmon", 6, 138],
      ["Bay Table", "Chocolate Mousse", 6, 126],
    ]);
    expect(b.sql).toHaveLength(5);
    expect(b.additionalLines).toBe(4);
  });
  it("C: 32 rows, first seven", () => {
    const c = by("C");
    expect(c.totalRows).toBe(32);
    expect(c.rowsNote).toBe("first 7 of 32 rows");
    expect(c.rows.map((r) => r[4])).toEqual([104.44, 63.72, 106.6, 69.12, 108.76, 70.2, 104.44]);
    expect(c.rows.every((r) => r[0] === 1 && r[1] === "Bay Table" && r[3] === 1)).toBe(true);
    expect(c.rows.map((r) => r[2])).toEqual(["01", "02", "03", "04", "05", "06", "07"].map((d) => `2026-12-${d}`));
    expect(c.sql).toHaveLength(1);
  });
  it("D: 16 rows, first seven", () => {
    const d = by("D");
    expect(d.totalRows).toBe(16);
    expect(d.rows).toHaveLength(7);
    expect(d.rows.slice(0, 3).map((r) => [r[2], r[3], r[4]])).toEqual([
      ["Morgan", "cancelled", 1],
      ["Morgan", "completed", 1],
      ["Morgan", "preparing", 1],
    ]);
    expect(d.rows.slice(3).every((r) => r[3] === "completed" && r[4] === 3)).toBe(true);
    expect(d.rows.slice(3).map((r) => r[2])).toEqual(["Patel", "Lee", "Reed", "Rivera"]);
  });
  it("E: life of a special", () => {
    expect(specialSteps).toHaveLength(4);
    expect(specialSteps[0].sql[0]).toBe(
      "CREATE TABLE IF NOT EXISTS daily_specials (item_id NUMBER PRIMARY KEY, special_price NUMBER, start_date DATE, end_date DATE, is_active CHAR NOT NULL)",
    );
    expect(specialSteps[1].sql[0]).toBe(
      "SELECT COUNT(*) AS row_count FROM DAILY_SPECIALS WHERE ITEM_ID = 4 AND SPECIAL_PRICE = 16 AND IS_ACTIVE = 'Y';",
    );
    expect(specialSteps[1].outcome).toBe("INSERT · 1 row changed");
    expect(specialSteps[1].check?.rows).toEqual([[1]]);
    expect(specialSteps[2].sql[0]).toBe("UPDATE DAILY_SPECIALS SET SPECIAL_PRICE = 15 WHERE ITEM_ID = 4");
    expect(specialSteps[3].sql[0]).toBe("DELETE FROM DAILY_SPECIALS WHERE ITEM_ID = 4;");
    // the INSERT text is not visible in the screenshot, so none is stored
    expect(JSON.stringify(specialSteps)).not.toMatch(/INSERT INTO/i);
  });
  it("F: the gated block", () => {
    expect(gated.sql.join("\n")).toBe(`BEGIN
  FOR r IN (SELECT ITEM_ID, SPECIAL_PRICE FROM DAILY_SPECIALS WHERE IS_ACTIVE = 'Y' AND END_DATE < CURRENT_DATE AND SPECIAL_PRICE > 17) LOOP
    UPDATE DAILY_SPECIALS SET IS_ACTIVE = 'N' WHERE ITEM_ID = r.ITEM_ID;
    DBMS_OUTPUT.PUT_LINE('ITEM ' || r.ITEM_ID || ': PRICE ' || r.SPECIAL_PRICE);
  END LOOP;
END;`);
    expect(gated.risk).toBe("PROGRAMMABLE_EXECUTION");
    expect(gated.target).toBe("DAILY_SPECIALS");
    expect(gated.undo).toBe("UNAVAILABLE");
    expect(gated.undoReason).toBe("A committed change has no verified reversal at approval time.");
    expect(gated.token).toBe("DAILY_SPECIALS");
  });
});
