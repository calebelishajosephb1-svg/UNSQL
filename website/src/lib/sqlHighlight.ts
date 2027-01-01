export type TokenKind = "kw" | "fn" | "str" | "num" | "txt";
export interface Token {
  k: TokenKind;
  v: string;
}

const KW = new Set(
  "SELECT FROM JOIN LEFT RIGHT INNER OUTER ON WHERE GROUP BY ORDER AS AND OR NOT NULL IF EXISTS CREATE TABLE PRIMARY KEY DISTINCT DESC ASC UPDATE SET DELETE INSERT INTO VALUES WITH BEGIN END FOR IN LOOP DATE CHAR NUMBER".split(
    " ",
  ),
);
const FN = new Set("COUNT SUM AVG MIN MAX TO_CHAR PUT_LINE".split(" "));

export function tokenize(line: string): Token[] {
  const out: Token[] = [];
  const re = /('(?:[^']|'')*')|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z_0-9]*)|(\s+)|(.)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(line))) {
    if (m[1]) out.push({ k: "str", v: m[1] });
    else if (m[2]) out.push({ k: "num", v: m[2] });
    else if (m[3]) {
      const up = m[3].toUpperCase();
      // identifiers followed by "(" are treated as functions when known
      if (FN.has(up)) out.push({ k: "fn", v: m[3] });
      else if (KW.has(up)) out.push({ k: "kw", v: m[3] });
      else out.push({ k: "txt", v: m[3] });
    } else out.push({ k: "txt", v: m[0] });
  }
  return out;
}
