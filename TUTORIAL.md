# UNSQL 1.0 · From a first query to a reviewed change

Follow a fictional delivery team. Three depots handle six shipments. You will find out which depot has the most ready shipments, check a fee, and decide whether to approve a change. You can do the SQL exercises offline with one SQLite file.

[Install](#install) · [Sample database](#sample-database) · [Navigation](#navigation) · [Connections](#connections) · [Models](#models) · [Queries](#queries) · [Approvals](#approvals) · [Command reference](#command-reference) · [Old commands](#old-commands) · [Keyboard](#keyboard) · [Shell](#shell) · [Troubleshooting](#troubleshooting) · [Security](#security-and-release-checks) · [Capture](#reproduce-the-screenshots)

## Install

Use a terminal with true colour and Node.js 22 or later. Check `node -v` and `npm -v`. The npm package brings the application, Go UI, Python runtime and clients for your machine. Your first run needs access to GitHub Releases and the npm registry.

~~~sh
npm install -g unsql-tui
unsql
~~~

For a one-off launch use `npx unsql-tui`. To check your installation, run `unsql --version` and `unsql run --db :memory: "SELECT 6 * 7 AS answer;"` from the shell. Look for **1.0.0** and **42**. If PowerShell blocks npm scripts, use `npm.cmd`, `npx.cmd` and `unsql.cmd`.

![The blue UNSQL wordmark above the SQL composer on the SQLite start screen](docs/screenshots/home.png)

The top right identifies the database. Check the policy in the footer before each change. **Model unconfigured** means you can still use SQL and commands. A new in-memory database disappears on exit.

## Sample database

Save [demo.cjs](scripts/demo.cjs) in a new folder. Open a terminal there. This example uses the SQLite module bundled with Node 22.13 or later. It refuses to overwrite a file. You can run this offline once the runtime has been cached.

~~~sh
node --experimental-sqlite demo.cjs
unsql run --db shipments.sqlite "SELECT COUNT(*) AS shipments FROM shipments;"
unsql --db shipments.sqlite
~~~

Look for **six synthetic shipments** followed by a count of **6**. The script creates the same three tables and one view used in the walkthrough. Keep that terminal in this folder. A file name in another folder can select a different database.

## Navigation

Type **/** at the start of the composer. The menu stays attached to your input. Type a command prefix or a task such as `/database`. Up and Down move the highlight. **Tab** completes the name so you can supply an argument. **Enter** opens the selected action. **Esc** closes the menu. A short prefix for exit, disconnect, init, clear or resume completes first so a stray Enter cannot run it.

![The command menu opens above the active composer](docs/screenshots/palette.png)

![Searching for database leaves the connection action](docs/screenshots/search.png)

A typo such as `/conect` produces a suggestion. Press Esc and edit it. UNSQL never submits an unknown slash command as an AI request.

![Correction offered for a misspelled connect command](docs/screenshots/suggestion.png)

## Connections

1. Press **Ctrl+O** or use `/connect`. Choose **Add a connection**. Local services appear first. Pick the port you want when several instances appear. Press **Ctrl+R** to rescan. **F5** jumps straight to engines.
2. Search for **sqlite**, then press Enter. Press **F2** to choose a file in the launch folder, enter another existing path, or use `:memory:`. Tab to **Profile name**, enter `training`, then press **Ctrl+S**. A saved file profile stores the path. Use **F4** for one session.
3. Type `/status`, then `/tables`. Check the engine and expected tables. Reopen with `/connect training`. Profile names use 1–40 lowercase letters, digits, hyphens and underscores, starting with a letter or digit.

![Picker showing local files, available clients and server engines](docs/screenshots/engines.png)
![F2 lists local SQLite files before opening a connection](docs/screenshots/files.png)
![SQLite form filled in with a synthetic filename and profile](docs/screenshots/sqlite.png)

### Connect without saving

Type /connect, choose a profile or choose Add. F4 keeps a new login for this session. Saving the choice makes it available after restart. On the next launch type /connect training to reopen the sample. If you need server authentication, supply it in the masked password field.

### Connecting to a server

Select a driver and enter host, port, account and password in the form. The picker checks common loopback ports. A listening port is a hint. You still need valid credentials and access. **F2** requests a catalog from PostgreSQL, MySQL, MariaDB, SQL Server or ClickHouse. Pick an accessible database, or type its name. For Oracle use a service name. For Db2 use an alias. Press **Esc** to go back. The wizard has no general network scan.

**Ctrl+S** uses the system credential store for a server login and saves an opaque reference locally. On Linux use an unlocked desktop secret service. A vault error means you can use **F4** for the current session. Keep the password out of the slash input, shell arguments and logs. For TLS options or a nonstandard setup, point a named profile to an environment variable using `UNSQL_CONNECTION_PROFILES`. See [the driver matrix](README.md#platforms) for system requirements and architecture exclusions.

The last saved database reopens on launch. Use `/disconnect` to stop reconnecting.
For SQLite, DuckDB and Access, **F2** lists up to 200 matching filenames in the current directory. It skips hidden dot files, symlinks and nested folders. Pick one with Enter. UNSQL opens it only when you connect.

If you moved a database file, press **F5** and choose the file again.

**Access dates.** Use native ACE syntax, such as `SELECT Year(#2025-01-02#) AS measured FROM orders`.
The year is 2025 for each row. Use `Date()` for today's date and `Now()` for the current date and time.
The Windows Access ODBC driver rejected `CURRENT_DATE` and `CURRENT_TIMESTAMP` in the reference probes.
If the date delimiters are incomplete, correct the literal and submit it again.

## Models

**F6** or `/model` opens saved AI providers. Choose a profile with Enter,
or select **Add an AI provider**. Press **Ctrl+N** to jump to the form.

![Saved providers, Add and Environment models](docs/screenshots/providers.png)

1. Name the profile. For example, use `local` for a model server on your laptop.
2. Enter its OpenAI-compatible API root. A local server might use
   `http://127.0.0.1:11434/v1`. A hosted service requires HTTPS. Check the
   host carefully. Omit the final `/models` or `/chat/completions` path.
3. Tab to **API key**. Paste the key here. The field masks typed and pasted
   text. Local loopback servers may accept an empty field. Use Ctrl+U to clear it.
4. Press **F2** to fetch the model catalog from that address with your key.
   Filter by name, then use arrows and Enter. Page Up and Page Down move a page, Home and End jump to either end of the list. If the provider lacks a catalog,
   type its model ID directly. Check the ID before saving.
5. **Ctrl+S** saves the selection and the OS vault holds the key. **F4** uses
   the current draft once. Check the current model after closing the form.
   A saved selection is restored on restart when the keychain is unlocked.

![Provider setup with no secret entered](docs/screenshots/provider-edit.png)

**Ctrl+E** edits the highlighted profile. A blank key keeps the saved key
at the original API address. Changing a hosted address requires re-entry.
**Ctrl+D** then **Y** deletes a profile and its stored key. Esc backs out.
A 401 or 403 means the endpoint rejected authentication or catalog access.
A 429 means wait before retrying. Switch to manual entry if the catalog is too large.

### Environment models

Choose **Environment models** to use an existing provider variable such as
`NVIDIA_API_KEY` or `OPENROUTER_API_KEY`. Type a fragment and press Enter
on the desired model. Restarting requires access to the same variable.
The selected model can send your request and relevant schema to that provider.
For local SQL, skip this step.

![Filtering the environment model list](docs/screenshots/model-search.png)

## Queries

Paste this read into the composer and press **Enter**.

~~~sql
SELECT d.name AS depot, s.status, COUNT(*) AS shipments,
       SUM(s.fee_cents) AS total_fee_cents
FROM shipments AS s JOIN depots AS d ON d.id = s.depot_id
GROUP BY d.name, s.status ORDER BY d.name, s.status;
~~~

![Five grouped result rows and the SQL that produced them](docs/screenshots/query-results.png)

Check the columns before reading the amounts. A fee of 720 means 720 cents, or 7.20 in the currency’s major unit. The five rows are grouped totals from six shipments. Press **↑** with an empty composer, move to a result and press **Enter**. **Esc** returns through the layers. The inspector lists each field separately, so a long row stays readable at a small width.

![Inspecting the first result as individual named fields](docs/screenshots/row-inspector.png)

Try `SELECT id FROM unknown_table;`. A schema check can reject the query before the database receives it. Read the explanation, then use `/tables` and retry with `shipments`. A validation failure can leave the database error list empty.

![UNSQL explains why a query against a missing table failed](docs/screenshots/query-error.png)

## Approvals

Start in **Plan**. To practise a write on the disposable file, use `/workflow build` and submit `UPDATE shipments SET fee_cents = 500 WHERE id = 101;`. Check the database, exact SQL, intended row and recovery information. **Deny** is the default. Press Esc to decline. To accept after review, move the selection to Approve and press Enter. Verify with `SELECT fee_cents FROM shipments WHERE id=101;`. The approved example returns 500. Default-denied writes leave the original 420 intact.

![An UPDATE with the target, risk, reversal information and an explicit decision](docs/screenshots/approval.png)

A destructive operation can require typing a confirmation token. The recorded test asked to drop a synthetic table and then pressed **Esc**. It verified the table still existed. Reversal can be unavailable even for an approved write. Use `/workflow plan` when you finish. **Ctrl+C** during execution requests cancellation. Check the final state before retrying any write.

![The destructive approval asks for text and starts on Deny](docs/screenshots/destructive-approval.png)

## Command reference

Use the composer for each example. The last column opens the actual screen. Some examples intentionally show an empty result or usage instructions. The small SQLite sample has one page and contains no stored routines. Empty states show what to do when a feature has no data.

| Command | Try this | What to expect | Screen |
| --- | --- | --- | --- |
| `/connect` | `/connect` | Select Add a connection or switch to a saved profile with Enter. A failed login leaves the previous profile selected. | [View /connect](docs/screenshots/connect.png) |
| `/tables` | `/tables` | Find depots and shipments in the table inventory. The list includes views. | [View /tables](docs/screenshots/tables.png) |
| `/describe` | `/describe shipments` | Inspect the primary key, types and nullability before writing a join. | [View /describe](docs/screenshots/describe.png) |
| `/model` | `/model` | Add or edit a provider, fetch models or choose Environment models. Esc goes back. | [View /model](docs/screenshots/model.png) |
| `/workflow` | `/workflow plan` | Set Plan for this session. Use /workflow build for approval-gated operations. | [View /workflow](docs/screenshots/workflow.png) |
| `/help` | `/help` | Scroll the grouped reference with arrows or Page Down. Esc closes it. | [View /help](docs/screenshots/help.png) |
| `/status` | `/status` | Check the engine, database and adapter access. The workflow policy in the footer can be more restrictive. | [View /status](docs/screenshots/status.png) |
| `/disconnect` | `/disconnect` | Close the active database. Use /connect to reopen a saved profile. | [View /disconnect](docs/screenshots/disconnect.png) |
| `/schema` | `/schema shipments` | Inspect the table shape. Omit the name for all definitions. | [View /schema](docs/screenshots/schema.png) |
| `/explain` | `/explain SELECT id FROM shipments WHERE id=101` | Look for a primary key lookup. Estimated plans depend on the engine. | [View /explain](docs/screenshots/explain.png) |
| `/export` | `/export` | Review the selected read query and CSV name. Esc closes without saving. | [View /export](docs/screenshots/export.png) |
| `/more` | `/more` | Advance one cached page. Five grouped rows fit on one page, so this shows the end. | [View /more](docs/screenshots/more.png) |
| `/prev` | `/prev` | Return one page. At the start, the first page stays selected. | [View /prev](docs/screenshots/prev.png) |
| `/errors` | `/errors` | Read the most recent engine diagnostic. A policy check appears in the failed turn itself. | [View /errors](docs/screenshots/errors.png) |
| `/plan` | `/plan` | See the latest steps. Use /plan list for saved plans and /plan show followed by an ID to inspect one. | [View /plan](docs/screenshots/plan.png) |
| `/resume` | `/resume` | Check for unfinished work. A completed plan stays complete. Pending steps can request fresh approval. | [View /resume](docs/screenshots/resume.png) |
| `/report` | `/report` | Read the most recent turn report. Provide a turn ID to find a saved report. | [View /report](docs/screenshots/report.png) |
| `/sessions` | `/sessions` | Get session IDs and times. Use /sessions show followed by a session ID for details. | [View /sessions](docs/screenshots/sessions.png) |
| `/audit` | `/audit` | Scroll the current session’s events and outcomes. Review sensitive material before sharing. | [View /audit](docs/screenshots/audit.png) |
| `/triggers` | `/triggers` | List triggers. Add a table name to narrow the list. The sample has none. | [View /triggers](docs/screenshots/triggers.png) |
| `/routines` | `/routines` | Check for functions and procedures. SQLite has no stored routines here. | [View /routines](docs/screenshots/routines.png) |
| `/sequences` | `/sequences` | Check for number generators. SQLite has no independent sequences here. | [View /sequences](docs/screenshots/sequences.png) |
| `/source` | `/source shipments` | Read the table definition. Source visibility depends on privileges and engine. | [View /source](docs/screenshots/source.png) |
| `/init` | `/init` | Create UNSQL.md in the working folder and pin its hash. Review the file before using /init overwrite. | [View /init](docs/screenshots/init.png) |
| `/clear` | `/clear` | Return to an empty workspace. The database and access mode survive clearing the view. | [View /clear](docs/screenshots/clear.png) |
| `/exit` | `/exit` | Submit to quit and restore the shell. The screen shows the selection just before Enter. | [View /exit](docs/screenshots/exit.png) |

### Worked examples

Open these screens with the exact commands below. Examples that require a database connection assume you have opened the demo file. Reconnect after practising disconnect.

#### /connect

Example: `/connect`. Select Add a connection or switch to a saved profile with Enter. A failed login leaves the previous profile selected.

![UNSQL /connect example using the synthetic project](docs/screenshots/connect.png)

#### /tables

Example: `/tables`. Find depots and shipments in the table inventory. The list includes views.

![UNSQL /tables example using the synthetic project](docs/screenshots/tables.png)

#### /describe

Example: `/describe shipments`. Inspect the primary key, types and nullability before writing a join.

![UNSQL /describe example using the synthetic project](docs/screenshots/describe.png)

#### /model

Example: `/model`. Add or edit a provider, fetch models or choose Environment models. Esc goes back.

![UNSQL /model example using the synthetic project](docs/screenshots/model.png)

#### /workflow

Example: `/workflow plan`. Set Plan for this session. Use /workflow build for approval-gated operations.

![UNSQL /workflow example using the synthetic project](docs/screenshots/workflow.png)

#### /help

Example: `/help`. Scroll the grouped reference with arrows or Page Down. Esc closes it.

![UNSQL /help example using the synthetic project](docs/screenshots/help.png)

#### /status

Example: `/status`. Check the engine, database and adapter access. The workflow policy in the footer can be more restrictive.

![UNSQL /status example using the synthetic project](docs/screenshots/status.png)

#### /disconnect

Example: `/disconnect`. Close the active database. Use /connect to reopen a saved profile.

![UNSQL /disconnect example using the synthetic project](docs/screenshots/disconnect.png)

#### /schema

Example: `/schema shipments`. Inspect the table shape. Omit the name for all definitions.

![UNSQL /schema example using the synthetic project](docs/screenshots/schema.png)

#### /explain

Example: `/explain SELECT id FROM shipments WHERE id=101`. Look for a primary key lookup. Estimated plans depend on the engine.

![UNSQL /explain example using the synthetic project](docs/screenshots/explain.png)

#### /export

Example: `/export`. Review the selected read query and CSV name. Esc closes without saving.

![UNSQL /export example using the synthetic project](docs/screenshots/export.png)

#### /more

Example: `/more`. Advance one cached page. Five grouped rows fit on one page, so this shows the end.

![UNSQL /more example using the synthetic project](docs/screenshots/more.png)

#### /prev

Example: `/prev`. Return one page. At the start, the first page stays selected.

![UNSQL /prev example using the synthetic project](docs/screenshots/prev.png)

#### /errors

Example: `/errors`. Read the most recent engine diagnostic. A policy check appears in the failed turn itself.

![UNSQL /errors example using the synthetic project](docs/screenshots/errors.png)

#### /plan

Example: `/plan`. See the latest steps. Use /plan list for saved plans and /plan show followed by an ID to inspect one.

![UNSQL /plan example using the synthetic project](docs/screenshots/plan.png)

#### /resume

Example: `/resume`. Check for unfinished work. A completed plan stays complete. Pending steps can request fresh approval.

![UNSQL /resume example using the synthetic project](docs/screenshots/resume.png)

#### /report

Example: `/report`. Read the most recent turn report. Provide a turn ID to find a saved report.

![UNSQL /report example using the synthetic project](docs/screenshots/report.png)

#### /sessions

Example: `/sessions`. Get session IDs and times. Use /sessions show followed by a session ID for details.

![UNSQL /sessions example using the synthetic project](docs/screenshots/sessions.png)

#### /audit

Example: `/audit`. Scroll the current session’s events and outcomes. Review sensitive material before sharing.

![UNSQL /audit example using the synthetic project](docs/screenshots/audit.png)

#### /triggers

Example: `/triggers`. List triggers. Add a table name to narrow the list. The sample has none.

![UNSQL /triggers example using the synthetic project](docs/screenshots/triggers.png)

#### /routines

Example: `/routines`. Check for functions and procedures. SQLite has no stored routines here.

![UNSQL /routines example using the synthetic project](docs/screenshots/routines.png)

#### /sequences

Example: `/sequences`. Check for number generators. SQLite has no independent sequences here.

![UNSQL /sequences example using the synthetic project](docs/screenshots/sequences.png)

#### /source

Example: `/source shipments`. Read the table definition. Source visibility depends on privileges and engine.

![UNSQL /source example using the synthetic project](docs/screenshots/source.png)

#### /init

Example: `/init`. Create UNSQL.md in the working folder and pin its hash. Review the file before using /init overwrite.

![UNSQL /init example using the synthetic project](docs/screenshots/init.png)

#### /clear

Example: `/clear`. Return to an empty workspace. The database and access mode survive clearing the view.

![UNSQL /clear example using the synthetic project](docs/screenshots/clear.png)

#### /exit

Example: `/exit`. Submit to quit and restore the shell. The screen shows the selection just before Enter.

![UNSQL /exit example using the synthetic project](docs/screenshots/exit.png)

### Reading results and saved work

Try /plan list before choosing a plan from an earlier run. The empty state is normal for a new workspace.

![The saved-plan list in a new workspace](docs/screenshots/plan-list.png)

In the export form, enter a SELECT and a fresh CSV filename. Inspect the returned count and destination. For JSON enter `/export ready.json SELECT id, fee_cents FROM shipments WHERE status='ready'` in the composer. Protect the file like the source data. A repeated export can fail if the file exists. Prefer a fresh name.

### Discovery and policy limits

If the result expired, rerun the read. The runtime retains a bounded page buffer. /more and /prev move through that buffer. A driver may cap an initial read, so start with a narrow ordered SELECT. Use /plan list and /plan show with an ID before /resume. A request can require a fresh approval when you continue. In Plan, a disallowed statement can be rejected before it reaches the engine.

## Old commands

The first column covers compatibility spellings. Use the rightmost column for new work. The core still accepts older protocol names internally.

| Old command | Purpose | Problem | Current command |
| --- | --- | --- | --- |
| `/connections` | Add or change a profile | Too many verbs opened the same picker | `/connect` |
| `/use` | Open a named connection | Activation and the picker used different verbs | `/connect <name>` |
| `/add` | Go directly to engine selection | A second entry duplicated the Add action | `/connect → Add (F5)` |
| `/conn` | Add or change a profile | Too many verbs opened the same picker | `/connect` |
| `/connection` | Inspect the current connection | Singular looked like a second picker | `/status` |
| `/models` | Choose the active model | Plural and singular opened the same selector | `/model` |
| `/mode` | Set Plan or Build | Mode and model shared a prefix | `/workflow` |
| `/session` | Find previous work | Singular suggested the active session only | `/sessions` |
| `/to-csv` | Save results | An encoding name hid the general action | `/export` |
| `/to_csv` | Save results | An encoding name hid the general action | `/export` |
| `/quit` | Return to the shell | Several names for one exit | `/exit` |
| `/list` | Find tables and views | A generic list could mean profiles | `/tables` |
| `/functions` | Find functions and procedures | Only one object subtype was named | `/routines` |
| `.help` | Open the guide | Mixed punctuation | `/help` |
| `.tables` | Find tables and views | A generic list could mean profiles | `/tables` |
| `.schema` | Read definitions | Mixed punctuation | `/schema` |
| `.quit` | Return to the shell | Several names for one exit | `/exit` |
| `/undo` | Reverse a write | No general verified inverse | Retired. Check /audit and propose a correction explicitly. |
| `/trust-function` | Grant persistent trust | Requires a verified approval | Hidden and refused. Inspect with /source. |
| `/set apikey` | Supply a credential | Typed credentials can remain in history | Use the masked field in /model. |

![The legacy trust request is refused and settings remain intact](docs/screenshots/trust-function.png)

**One grammar.** A noun opens a picker or inspection panel. Add a name to target an object, as in `/connect training` and `/describe shipments`. Use subcommands for a collection, as in `/sessions list` or `/plan show <id>`. Use `/workflow plan` to set permissions. Use `/plan` to inspect steps. Compatibility commands stay out of the menu.


![The build mode step in the SQLite workflow](docs/screenshots/build-mode.png)
## Keyboard

For a new database, try these six actions in order. Ctrl+O opens profiles. F5 opens the engine picker. F6 opens models. /workflow plan enables a read-only review. /tables lists objects. /describe shipments shows the fields to query. Leaving a picker with Esc preserves the previous selection.


![Shortcuts and the grouped guide](docs/screenshots/help.png)


Shortcuts depend on the focused panel. Esc closes the current layer. Use the composer for commands. When the input is empty, Tab changes permissions, so always recheck the label.

| Where | Keys | Result |
| --- | --- | --- |
| Composer | Enter, /, Ctrl+P, Esc | Submit, find an action, open the palette from empty input, dismiss or clear. |
| Composer | Tab, ↑ ↓, PgUp/PgDn, Home/End | Toggle Plan/Build on empty input. Move between cards and results, scroll expanded rows and jump to the top or bottom. |
| Composer | ← →, Backspace, Delete, Ctrl+A, Home/End | Edit a line. Ctrl+E opens export here, so use End to reach the last character. |
| Shortcuts | Ctrl+O, F5, F6 or Ctrl+M | Saved connections, new connection, model picker. Prefer F6 in consoles that translate Ctrl+M to Enter. |
| Results | F2, F3, F4, Ctrl+Y, Ctrl+E | Toggle reasoning, show SQL, show the request, copy SQL, export. Terminal clipboard support varies. |
| Multiple results | [ and ] | Browse the previous and next result set with empty input. |
| Pickers | Type to filter, ↑ ↓, Enter, Esc | Move the highlight, open a choice or close the picker. Tab in slash search completes the name. |
| Connection | Tab/Shift+Tab, ↑ ↓, Enter, Ctrl+V, Ctrl+U | Change field, advance, paste or clear the focused value. Enter on the last field saves. |
| Connection | F2, F4, Ctrl+S, Esc | Browse a server catalog, connect for this session, save and connect, go back. |
| Grid | ↑ ↓ ← → or K J H L, Home/End, PgUp/PgDn or Ctrl+U/D | Move a row, pan horizontally, jump or page locally. /more and /prev control the result cursor. |
| Grid | Enter, C, X, Esc/I, T/F2, Tab | Inspect row, copy SQL, export, focus input, toggle detail, change mode. |
| Inspector | ↑ ↓ or K/J, PgUp/PgDn, C, Y, Esc/Q | Change row, scroll details, copy SQL, copy row JSON, return to results. |
| Panels | ↑ ↓, PgUp/PgDn, Esc/Q/Enter | Scroll a line, move a page, close. |
| Approval | Tab or ← →, Enter, Esc, ↑ ↓, PgUp/PgDn | Choose, confirm, deny or scroll the evidence. For ordinary approvals Y or A approves and N denies immediately. In a typed challenge these characters edit the response. |
| CSV export | Tab or ↑ ↓, Enter, Esc | Switch query and file fields, export, cancel. |
| Work in progress | Ctrl+C | Request cancellation. Repeating it quits. Verify engine state before repeating any write. |
| Idle | Ctrl+Q, Ctrl+C twice | Quit. A modal or focused grid may handle Ctrl+C immediately. |

## Shell

Use a separate terminal outside the composer. Run `unsql --help` to see the local parser. The core and the TUI are separate processes. These examples link to the closest interactive view.

| Command | Example | Expected outcome | Screen |
| --- | --- | --- | --- |
| Launch | `unsql` or `unsql ui` | Start the interactive client. Use `unsql --db shipments.sqlite` for the project. | [Home](docs/screenshots/home.png) |
| Read | `unsql run --db shipments.sqlite --format json "SELECT id FROM shipments ORDER BY id;"` | Six rows. Headless requests that need approval fail closed. | [Grid](docs/screenshots/query-results.png) |
| Health | `unsql doctor --format json` | Check drivers, permissions and health. | [Status](docs/screenshots/status.png) |
| History | `unsql sessions list` and `unsql sessions show <session_id>` | Inspect a session. Substitute the ID without angle brackets. | [Sessions](docs/screenshots/sessions.png) |
| Report | `unsql report <turn_id>` | Generate or inspect a saved report. | [Report](docs/screenshots/report.png) |
| Retention | `unsql audit purge --help` | Read retention flags. Supplying an ID deletes that session log and records a deletion marker. Review retention requirements first. | [Audit](docs/screenshots/audit.png) |
| Protocol | `unsql ui-server --help` | Show parameters for the local stdio process. | [Client](docs/screenshots/home.png) |
| Integrations | `unsql mcp-server --help` | Review options for an MCP client. Use a disposable DB in Plan. | [Read policy](docs/screenshots/workflow.png) |

## Troubleshooting

**Worked recovery.** Enter SQL directly to avoid a provider dependency. For a data question, configure a model first. To check a write, inspect /plan and its target, explicitly switch to Build and review the approval. A request denied during preflight may leave /errors empty. If an error panel refers to an adapter-specific capability, /status tells you which engine is active. Search /help and use the matching catalog commands.



| Symptom | Check | Recovery |
| --- | --- | --- |
| Command missing | `npm prefix -g` and `Get-Command unsql -All` or `type -a unsql` | Add the prefix to PATH on Windows or its bin folder on Unix. Reopen your terminal. |
| Download or hash error | Check the matching GitHub release, disk space and outbound HTTPS. | Fix network access and retry. A mismatched digest blocks extraction. |
| No tables | Check /status. An in-memory database starts empty. | Pick the existing file in /connect and check its name with /tables. |
| Vault or login error | Check engine, host, role, TLS, local driver and OS vault. | Try F4. If the login works, unlock your credential store before saving. |
| Catalog empty | F2 uses your account’s visibility. Some engines require direct entry. | Type the known database name. Assign a least-privilege role. |
| Model unavailable | Check the provider variable in the same launch environment. | Restore access locally, restart and open F6. |
| Query stopped | Check /errors, /status and /audit. Schema validation can stop a statement before the engine. | Fix the name or policy. Verify the database state before retrying a write. |
| Wide SQL | Expand the terminal to 100 × 32 or more. | Use F3 to see full SQL, inspect a row or narrow the SELECT. |

Upgrade with `npm install -g unsql-tui@latest`. Check `unsql --version`. To try a specific release use `npx unsql-tui@1.0.0`. Remove with `npm uninstall -g unsql-tui`. Cached runtimes, profiles, saved credentials and databases have separate lifetimes. Remove saved server logins through the operating system’s credential manager.

### When a server rejects your query

Use /errors to see the engine’s diagnostic, /status to confirm the database, and /describe to check column names. If a statement is still running, ask for cancellation with Ctrl+C. Wait for a stable response and reconnect if needed. F3 opens generated SQL for inspection. Press Esc to return.

## Security and release checks

Use a read-only database account for analysis. Check generated SQL, parameters and approval scope even with a trusted provider. Query text and output can appear in audit files. Protect state, exports and reports. Review them before sharing. Avoid sending sensitive data to an AI provider. SQL approvals cannot guarantee recovery after a commit.

Install Gitleaks and TruffleHog locally. Run `git config core.hooksPath .githooks` to enable the staged gate, then `python scripts/secret_gate.py --history` on a full clone. Scans use offline detection and suppress raw findings. A match blocks publication. The release workflow also verifies checksums and extracts and scans every native runtime and npm archive.

Choose **Run workflow** on the [release workflow](.github/workflows/release.yml) to test without publishing. Only matching version tags may publish. The npm CLI downloads the native archive on first use and compares the SHA-256 with the one bundled in its package.

### Before signing a release

Open the version-tagged Actions run and verify every platform, including startup, exit, SQLite and the launcher. Install the exact public npm version in an empty directory and run the sample again. A manual run never publishes. Tag the tested commit only once. A rerun checks the released bytes before it can finish a partially published version.

## Reproduce the screenshots

These are real ConPTY sessions with synthetic data, rendered from terminal cells. The driver creates a disposable SQLite project and data directory. It compares query results with a separate SQLite read, checks an approved update, denies a drop, checks the terminal text for sensitive material, then verifies shell restoration. Run from a Windows source checkout using the [build prerequisites](README.md#build-from-source).

~~~powershell
uv sync --locked
uv pip install pywinpty pyte pillow
go -C clients/tui build -trimpath -buildvcs=false -o ../../unsql-tui.exe .
uv run --no-sync python -m scripts.capture_tutorial ./unsql-tui.exe
uv run --no-sync python scripts/check_tutorial.py
~~~

The gallery is in `docs/screenshots/`. Inspect frames before publication. Generated IDs, detected drivers and model names can vary. Pass the unpacked native executable to capture that build.
