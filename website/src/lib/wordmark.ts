/** One matrix drives the SVG wordmark, the favicon and the 3D wordmark. */
export const LETTERS: Record<string, string[]> = {
  U: ["1001", "1001", "1001", "1001", "1111"],
  N: ["1001", "1101", "1011", "1001", "1001"],
  S: ["1111", "1000", "1111", "0001", "1111"],
  Q: ["1111", "1001", "1011", "1011", "1111"],
  L: ["1000", "1000", "1000", "1000", "1111"],
};

export const WORD = ["U", "N", "S", "Q", "L"] as const;
const GAP = 2;
const LETTER_W = 4;

export interface Cell {
  x: number;
  y: number;
  /** column index of the letter this cell belongs to */
  letter: number;
}

export function wordmarkCells(): Cell[] {
  const cells: Cell[] = [];
  WORD.forEach((ch, li) => {
    const ox = li * (LETTER_W + GAP);
    LETTERS[ch].forEach((row, y) => {
      [...row].forEach((bit, x) => {
        if (bit === "1") cells.push({ x: ox + x, y, letter: li });
      });
    });
    // Q has one tail cell: column 5, row 6 (1-indexed), below and right of the letter.
    if (ch === "Q") cells.push({ x: ox + LETTER_W, y: 5, letter: li });
  });
  return cells;
}

export const WORDMARK_COLS = WORD.length * LETTER_W + (WORD.length - 1) * GAP;
export const WORDMARK_ROWS = 6;

export function wordmarkSvgRects(): { x: number; y: number }[] {
  return wordmarkCells().map(({ x, y }) => ({ x, y }));
}

/** Just the letter U, for the favicon. */
export function letterUCells(): { x: number; y: number }[] {
  const out: { x: number; y: number }[] = [];
  LETTERS.U.forEach((row, y) => [...row].forEach((b, x) => b === "1" && out.push({ x, y })));
  return out;
}
