import { release } from "@/config/release";

export const faq: { q: string; a: string }[] = [
  {
    q: "Does my data go to a model?",
    a: "Natural language can send your prompt and schema context to the provider you choose. Use synthetic data for demos and never type passwords or keys into the composer. SQL and local commands do not use a model.",
  },
  {
    q: "Do I need a model?",
    a: "No. SQL and local commands work without one, and SQLite works without a server. For natural language you add your own provider key, which UNSQL keeps in the OS credential store.",
  },
  {
    q: "Will it ask before every change?",
    a: "UNSQL asks before actions that your policy marks as needing approval. Plan applies a read-only policy. Build can request changes. A destructive action can also require typed confirmation.",
  },
  {
    q: "Can every change be undone?",
    a: "No. UNSQL offers a reversal where a verified reversal exists. The approval screen shows when it is unavailable. Transactional rollback varies by statement and engine, so keep a backup before you approve a write.",
  },
  {
    q: "Which databases?",
    a: "SQLite, PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, Db2 and Access. Db2 was live-tested on Linux only (Windows connection not verified). Bundling a database client is not the same as verifying that engine. See the table of bundled clients per platform.",
  },
  {
    q: "Is npm available yet?",
    a:
      release.npm.status === "live"
        ? `Yes. Install it with npm install -g ${release.npm.packageName}. Node.js 22+ is required.`
        : "Not yet. The npm package is coming soon. Until then, build from source with Python 3.11+, uv and Go 1.27.5+.",
  },
];
