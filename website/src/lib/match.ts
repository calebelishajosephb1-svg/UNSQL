import { scenarios, type Scenario } from "@/content/scenarios";

const words = (s: string) => s.toLowerCase().match(/[a-z0-9]+/g) ?? [];

/** Match free text to the nearest recorded scenario by shared words. */
export function matchScenario(text: string): Scenario {
  const w = new Set(words(text));
  let best = scenarios[0];
  let bestScore = -1;
  for (const s of scenarios) {
    const pool = new Set([...s.keywords, ...words(s.question)]);
    let score = 0;
    for (const t of w) if (pool.has(t)) score += s.keywords.includes(t) ? 2 : 1;
    if (score > bestScore) {
      best = s;
      bestScore = score;
    }
  }
  return best;
}
