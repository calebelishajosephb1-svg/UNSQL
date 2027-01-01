import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { LETTERS, WORDMARK_COLS, wordmarkCells } from "@/lib/wordmark";
import { approvalReducer, initialApproval } from "@/lib/approval";
import { shots } from "@/content/screenshots";
import { matchScenario } from "@/lib/match";
import { faq } from "@/content/faq";

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

describe("content rules", () => {
  it("never uses the word Download or banned marketing words in the source", () => {
    const banned = /download|revolutionary|seamless|supercharge|unlock\b|the future of/i;
    const files = walk("src").filter((f) => /\.(ts|tsx)$/.test(f));
    for (const f of files) {
      const text = readFileSync(f, "utf8").replace(/browser_download_url/g, "");
      expect(text, f).not.toMatch(banned);
    }
  });
  it("uses exactly ten screenshots", () => {
    expect(shots).toHaveLength(10);
    expect(new Set(shots.map((s) => s.file)).size).toBe(10);
  });
  it("wordmark: 4x5 letters, Q has one tail cell", () => {
    for (const l of Object.values(LETTERS)) {
      expect(l).toHaveLength(5);
      l.forEach((r) => expect(r).toHaveLength(4));
    }
    expect(WORDMARK_COLS).toBe(28);
    expect(wordmarkCells().length).toBe(Object.values(LETTERS).flat().join("").split("1").length - 1 + 1);
  });
  it("matches free text to the nearest scenario", () => {
    expect(matchScenario("top dishes by revenue").id).toBe("B");
    expect(matchScenario("orders per customer by status").id).toBe("D");
    expect(matchScenario("sales per day in december").id).toBe("C");
  });
  it("answers the npm FAQ from config", () => {
    expect(faq.find((f) => f.q.startsWith("Is npm"))!.a).toMatch(/npm install -g unsql-tui/);
  });
  it("approval token reducer is importable", () => expect(approvalReducer(initialApproval, { type: "reset" })).toEqual(initialApproval));
});
