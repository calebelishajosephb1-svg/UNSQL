export const copy = {
  hero: {
    headline: "Talk to your database. Keep the last word.",
    line: "A model proposes the SQL. Deterministic code decides what runs.",
    secondary: "View on GitHub",
    placeholder: "Describe what you want to do…",
    takeover: "This demo replays recorded questions.",
  },
  stance: {
    one: "Models write SQL.",
    two: "They don't get to run it on their say-so.",
  },
  boundary: {
    heading: "The line between a proposal and a run.",
    intro:
      "Scroll. A question becomes SQL. The SQL crosses seven checks. A read goes through. A program that changes rows stops and waits for you.",
    skip: "Skip animation",
    decideHint: "Type DAILY_SPECIALS to enable Approve.",
  },
  ask: {
    heading: "Ask it the way you'd say it.",
    intro:
      "Four questions from a real session on a demo restaurant database. Pick one and watch the request become SQL, then rows.",
    sortNote: "Sorting is a website feature. The terminal browses rows in the order the database returns them.",
    flip: "See the real terminal",
    flipBack: "Back to the replay",
  },
  gate: {
    heading: "Plan refuses. Build asks.",
    intro: "The same request, under two policies.",
    request: "For each active special whose end date is before today and whose price is above 17 dollars, mark it inactive.",
    plan: { policy: "A read-only policy.", result: "Refused. Nothing runs.", why: "The request would change rows, so it stops at policy. No card is shown." },
    build: {
      policy: "Can request changes, within your database account and policy.",
      result: "Waits for your answer.",
      why: "A program that changes rows shows its risk and needs a typed token. Deny starts selected.",
      caption: "The real card, captured on Oracle 23. Select it to see the whole screen.",
    },
  },
  life: {
    heading: "One row, start to finish.",
    intro: "Four recorded requests on one table: create it, add a row, change the price, delete the row. Recorded in Build mode on Oracle 23.",
  },
  limits: {
    heading: "The database role is the real boundary.",
    statements: [
      "Client-side policy guards against mistakes. The database account is what actually limits access.",
      "UNSQL asks before actions that your policy marks as needing approval.",
      "Rollback is offered where a verified reversal exists. Some changes have none.",
    ],
    link: "Read the safety notes",
  },
  databases: {
    heading: "Eight databases. Know what ships with each.",
    intro: "Pick a database to see what it needs. Pick a platform to see which clients are bundled.",
    caveat: "Bundling a database client is not the same as verifying that engine.",
    oracle: "The screenshots on this site were captured on Oracle 23.",
  },
  install: {
    heading: "Get it running.",
    sourceNeeds: "Needs Python 3.11+, uv and Go 1.27.5+.",
    tryHeading: "Try it",
    tryIntro: "Paste this into the composer. It needs no tables.",
  },
  repo: { heading: "The repository" },
  faq: { heading: "Questions" },
} as const;

export const commands = [
  { cmd: "/ask", label: "Go to the Ask console", hint: "Four recorded questions" },
  { cmd: "/gate", label: "Compare Plan and Build", hint: "One request, two policies" },
  { cmd: "/install", label: "Open the install page", hint: "Source, npm and releases" },
  { cmd: "/docs", label: "Open the docs", hint: "Tutorial and commands" },
  { cmd: "/safety", label: "Open the safety notes", hint: "Risk, approval, audit, limits" },
  { cmd: "/workflow plan", label: "Set Plan, a read-only policy", hint: "Shows the 3D check refusing" },
  { cmd: "/workflow build", label: "Set Build, which can request changes", hint: "Shows the 3D check asking" },
  { cmd: "/github", label: "Open the repository on GitHub", hint: "New tab" },
] as const;
