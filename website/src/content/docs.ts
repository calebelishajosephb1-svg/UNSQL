export type Block =
  | { t: "p"; text: string }
  | { t: "code"; text: string; lang?: string }
  | { t: "ul"; items: string[] }
  | { t: "table"; head: string[]; rows: string[][] }
  | { t: "install" }
  | { t: "note"; text: string };

export interface DocSection {
  id: string;
  title: string;
  blocks: Block[];
}

export const docs: DocSection[] = [
  {
    id: "overview",
    title: "Overview",
    blocks: [
      {
        t: "p",
        text: "UNSQL is a terminal workspace for querying relational databases with SQL or plain language. Inspect generated SQL, browse and export results, review proposed changes and read the audit trail from the same session.",
      },
      {
        t: "p",
        text: "The language model proposes SQL. The execution core checks the proposal against the active dialect, schema, policy and approval requirements, then executes, verifies and records it. The Go terminal UI, the headless CLI and the MCP server share one Python execution layer.",
      },
      { t: "note", text: "SQL and local commands work without a model. Natural language uses your own provider key and can send the prompt and schema context to that provider." },
    ],
  },
  {
    id: "install",
    title: "Install",
    blocks: [
      { t: "p", text: "Install from npm, fetch a release archive, or build from source." },
      { t: "install" },
    ],
  },
  {
    id: "first-query",
    title: "Your first query",
    blocks: [
      { t: "p", text: "You can query SQLite without a server or an API key. Launch unsql and paste this into the composer:" },
      {
        t: "code",
        lang: "sql",
        text: "WITH orders(region, amount) AS (\n  VALUES ('North', 42), ('South', 19), ('North', 18)\n)\nSELECT region, SUM(amount) AS revenue\nFROM orders GROUP BY region ORDER BY revenue DESC;",
      },
      { t: "p", text: "Look for North 60 and South 19. The default SQLite database lives in memory for the session. For a persistent file, use unsql --db ./shop.sqlite." },
      { t: "code", text: 'unsql run --db :memory: "SELECT 6 * 7 AS answer;"' },
      { t: "p", text: "Type /help to find commands and /tables to inspect your database. Press Up from an empty composer to focus the results, Enter to inspect a row and Esc to return. F3 opens the full SQL." },
    ],
  },
  {
    id: "connections",
    title: "Connections",
    blocks: [
      {
        t: "ul",
        items: [
          "Press Ctrl+O or type /connect, then choose Add a connection. F5 opens the engine picker directly. Ctrl+R rescans local ports.",
          "For SQLite or Access, press F2 to pick a file in the launch directory, or enter a path. SQLite also accepts :memory:.",
          "For a server, fill in host, port, account and password. F2 lists the databases your account can see on PostgreSQL, MySQL, MariaDB and SQL Server. For Oracle enter the service name. For Db2 enter the database alias.",
          "Ctrl+S saves the profile and connects. F4 connects for this session without storing the password.",
        ],
      },
      { t: "p", text: "Server passwords go to the OS credential store through Python keyring. The local profile file holds a credential reference. UNSQL does not import .env files from a project." },
    ],
  },
  {
    id: "models",
    title: "Models",
    blocks: [
      { t: "p", text: "Press F6 or type /model. Choose Add an AI provider, name the profile, enter an OpenAI-compatible API base and paste a key into the masked field. F2 fetches the model catalog. Ctrl+S saves. F4 uses the draft once." },
      { t: "p", text: "Hosted providers need an HTTPS base. A local service can use loopback HTTP without a key. Choose Environment models to use an existing provider variable. A 401 or 403 means the endpoint rejected authentication. A 429 means wait before retrying." },
    ],
  },
  {
    id: "queries",
    title: "Reading results",
    blocks: [
      { t: "p", text: "Press Up with an empty composer to move into the results, then Enter on a row to open the inspector. Esc returns through the layers. /explain shows an estimated plan, which depends on the engine." },
      { t: "p", text: "A schema check can reject a query before the database receives it. Read the explanation, use /tables and retry." },
    ],
  },
  {
    id: "approvals",
    title: "Plan, Build and approvals",
    blocks: [
      { t: "p", text: "Plan applies a read-only policy. Build can request changes. Switch with /workflow plan, /workflow build, or Tab on an empty composer. Check the policy in the footer before each change." },
      {
        t: "ul",
        items: [
          "An approval shows the target, the exact SQL, the risk and the reversal information.",
          "Deny starts selected. Esc declines.",
          "A destructive request can require typing a confirmation token.",
          "Reversal can be unavailable even for an approved write. Transactional rollback varies by statement and engine.",
        ],
      },
      { t: "note", text: "UNSQL asks before actions that your policy marks as needing approval. The database account is the real security boundary." },
    ],
  },
  {
    id: "commands",
    title: "Command reference",
    blocks: [
      {
        t: "table",
        head: ["Command", "What it does"],
        rows: [
          ["/connect", "Add a connection or switch to a saved profile."],
          ["/tables", "List tables and views."],
          ["/describe shipments", "Inspect the primary key, types and nullability."],
          ["/model", "Add or edit a provider, or choose Environment models."],
          ["/workflow plan", "Set Plan. Use /workflow build for approval-gated operations."],
          ["/help", "Scroll the grouped reference."],
          ["/status", "Check the engine, database and adapter access."],
          ["/disconnect", "Close the active database."],
          ["/schema", "Inspect the table shape. Omit the name for all definitions."],
          ["/explain", "Show an estimated plan. It depends on the engine."],
          ["/export", "Review the query and CSV name, then save results."],
          ["/more, /prev", "Move through the cached result pages."],
          ["/errors", "Read the most recent engine diagnostic."],
          ["/plan", "See the latest steps. /plan list shows saved plans."],
          ["/resume", "Check for unfinished work. Pending steps can request fresh approval."],
          ["/report, /sessions, /audit", "Read turn reports, session history and the audit stream."],
          ["/triggers, /routines, /sequences, /source", "Inspect database objects, where the engine and your privileges allow it."],
          ["/init", "Create UNSQL.md in the working folder and pin its hash."],
          ["/clear, /exit", "Clear the view, or quit."],
        ],
      },
    ],
  },
  {
    id: "keyboard",
    title: "Keyboard",
    blocks: [
      {
        t: "table",
        head: ["Where", "Keys", "Result"],
        rows: [
          ["Composer", "Enter, /, Esc", "Submit, find an action, dismiss."],
          ["Composer", "Tab on empty input", "Toggle Plan and Build."],
          ["Shortcuts", "Ctrl+O, F5, F6", "Saved connections, new connection, model picker."],
          ["Results", "F2, F3, F4, Ctrl+Y, Ctrl+E", "Toggle reasoning, show SQL, show the request, copy SQL, export."],
          ["Grid", "Arrows or H J K L, Enter", "Move, then inspect a row."],
          ["Approval", "Tab or arrows, Enter, Esc", "Choose, confirm, deny."],
          ["Work in progress", "Ctrl+C", "Request cancellation. Check the final state before retrying any write."],
        ],
      },
    ],
  },
  {
    id: "shell",
    title: "Shell",
    blocks: [
      { t: "p", text: "The core and the TUI are separate processes. Headless requests that need approval fail closed." },
      {
        t: "table",
        head: ["Command", "Result"],
        rows: [
          ["unsql", "Start the interactive client. Use unsql --db shipments.sqlite for a file."],
          ['unsql run --db shipments.sqlite --format json "SELECT id FROM shipments ORDER BY id;"', "Run one read and print JSON."],
          ["unsql doctor --format json", "Check drivers, permissions and health."],
          ["unsql sessions list", "Inspect earlier sessions."],
          ["unsql mcp-server --help", "Options for an MCP client. Use a disposable database in Plan."],
        ],
      },
    ],
  },
  {
    id: "troubleshooting",
    title: "Troubleshooting",
    blocks: [
      {
        t: "table",
        head: ["Symptom", "Check", "Recovery"],
        rows: [
          ["Command missing", "Run Get-Command unsql -All on Windows or type -a unsql elsewhere.", "Add the install directory to PATH and reopen the terminal."],
          ["No tables", "Run /status. An in-memory database starts empty.", "Pick the existing file in /connect and check it with /tables."],
          ["Vault or login error", "Check engine, host, role, TLS, local driver and OS vault.", "Try F4. If the login works, open your credential store before saving."],
          ["Catalog empty", "F2 uses your account's visibility.", "Type the known database name. Use a least-privilege role."],
          ["Model unavailable", "Check the provider variable in the same environment.", "Restore access, restart and open F6."],
          ["Query stopped", "Check /errors, /status and /audit.", "Fix the name or policy. Verify the database state before retrying a write."],
          ["Wide SQL", "Is the terminal narrower than 100 × 32?", "Widen it, or use F3 to see the full SQL."],
        ],
      },
    ],
  },
  {
    id: "security",
    title: "Security and privacy",
    blocks: [
      {
        t: "ul",
        items: [
          "Start with a database role that can read only the objects you need. Database permissions apply in both workflows.",
          "Natural language can send your prompt and schema context to the selected provider. Never put passwords or provider keys in the composer.",
          "Treat reports, CSVs and session transcripts as private data. Query text and output can appear in audit files.",
          "Review SQL and keep a backup before approving a write.",
        ],
      },
    ],
  },
];
