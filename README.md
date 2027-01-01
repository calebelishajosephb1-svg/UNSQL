# UNSQL · 1.0

**Query a database from your terminal. Start with SQLite, follow a row into its details, and review a change before it touches a table.**

[Install](#quick-start) · [Illustrated tutorial](TUTORIAL.md) · [All commands](TUTORIAL.md#command-reference) · [What’s different](NOVELTY.md) · [Release downloads](https://github.com/calebelishajosephb1-svg/UNSQL/releases)

UNSQL is a terminal workspace for querying relational databases with SQL or
plain language. Inspect generated SQL, browse and export results, review
proposed changes, and read the audit trail from the same session.

![UNSQL home screen](docs/screenshots/home.png)

## Quick start

Install [Node.js 22+](https://nodejs.org/) with npm. Open a terminal and run:

~~~sh
npm install -g unsql-tui
unsql
~~~

For a one-off session:

~~~sh
npx unsql-tui
~~~

The first launch downloads [your platform’s release](https://github.com/calebelishajosephb1-svg/UNSQL/releases/latest),
verifies its SHA-256 against the npm package, then caches it under
`~/.unsql/runtimes`. The Go TUI, isolated Python runtime, core, and database
clients travel together. You can query SQLite without a server or an API key.

### Try it in 60 seconds

Launch `unsql` and paste this into the composer:

~~~sql
WITH orders(region, amount) AS (
  VALUES ('North', 42), ('South', 19), ('North', 18)
)
SELECT region, SUM(amount) AS revenue
FROM orders GROUP BY region ORDER BY revenue DESC;
~~~

Look for **North 60** and **South 19**. The default SQLite database lives in
memory for this session. For a persistent file, use `unsql --db ./shop.sqlite`.
In a script, try `unsql run --db :memory: "SELECT 6 * 7 AS answer;"`.

Type `/help` to find commands and `/tables` to inspect your database. Use
**Up** from an empty composer to focus results, **Enter** to inspect a row,
and **Esc** to return to the composer. **F3** opens the full SQL.
[NOVELTY.md](NOVELTY.md) describes the execution model.

## Find a task

Press **/** to open the menu above your input. Type a keyword, use **↑ ↓**
to choose and **Enter** to open. Press **Tab** to complete a name and **Esc**
to go back. The menu and `/help` share one command list.

| Task | Command | Shortcut |
| --- | --- | --- |
| Add or switch databases | `/connect` | Ctrl+O |
| Open a saved profile by name | `/connect reports` | |
| Check the active database | `/status` | |
| Choose a model | `/model` | F6 |
| Choose Plan or Build | `/workflow plan` or `/workflow build` | Tab on empty input |
| Explore tables and columns | `/tables`, then `/describe orders` | |
| Save results to CSV | `/export` | Ctrl+E |
| Clear the view | `/clear` | |
| Close the database | `/disconnect` | |
| Quit UNSQL | `/exit` | |

![Searchable command menu](docs/screenshots/palette.png)

## Read the result, then decide

Run a join, move through the grid and press **Enter** on a row. Press **F3** to inspect the SQL. For slow reads, try `/explain SELECT …` before you add an index.

![Synthetic shipment totals with SQL, workflow and results](docs/screenshots/query-results.png)

**Plan** applies a read-only policy. **Build** can request changes. Inspect the target, SQL, affected scope and reversal information. **Deny** starts selected. A destructive request can also require the displayed confirmation text. **Esc** declines it.

![An update awaits a decision with Deny selected](docs/screenshots/approval.png)

## Add a database

1. Type `/connect`, select **Add a connection** and press **Enter**. **F5** opens the engine picker directly.
   The engine picker shows which drivers are installed and which local service
   ports are open. It also checks visible services and nonstandard local ports. Press **Ctrl+R** to rescan. A listener is a hint. Sign in to verify the engine and account.
2. Choose your engine. For SQLite or Access, press **F2** to pick a file in the launch directory or enter an existing path. SQLite also accepts `:memory:` for a temporary workspace.
   For a server, fill in the host, port, database account, and password.
3. Press **F2** in the form to list databases your account can see on PostgreSQL,
   MySQL, MariaDB, or SQL Server. Select one with **Enter**, or type the
   name directly. For Oracle, enter the service name. For Db2, enter the database alias.
4. Give the profile a name and press **Ctrl+S** to save and connect. Use **F4** to
   connect for this session without storing the password. **Ctrl+O** opens saved
   profiles after a restart. UNSQL reopens your last saved connection on startup.
   Use `/disconnect` to clear that preference.

![Engine picker with local driver discovery](docs/screenshots/engines.png)

UNSQL saves server credentials in the OS credential store through
[Python keyring](https://keyring.readthedocs.io/en/stable/). The local profile
file holds a credential reference. For file-based databases, the profile stores the file path.
If the OS store is unavailable, use **F4** or an environment-backed profile.

## Platforms

The launcher selects a runtime by OS and Node architecture. The build and test
matrix uses Windows 11/Server 2025, macOS 15 (Intel), macOS 26 (Apple Silicon) and glibc Linux (Ubuntu 24.04).
Use native Node.js. Alpine/musl and 32-bit terminals are outside the matrix.

| Runtime | Bundled clients | Not bundled / unsupported |
| --- | --- | --- |
| Windows x64 | SQLite, PostgreSQL, MySQL/MariaDB (+ `cryptography`), SQL Server (`pyodbc`), Oracle, IBM Db2 (`clidriver`) | Access/SQL Server still need system ODBC drivers; Db2 live-tested on Linux only (`SQL1042C` on Windows) |
| Linux x64 | SQLite, PostgreSQL, MySQL/MariaDB (+ `cryptography`), SQL Server (`pyodbc`), Oracle, IBM Db2 (`clidriver`) | SQL Server needs ODBC Driver 18 + unixODBC; Access is Windows-only |
| macOS Apple Silicon | SQLite, PostgreSQL, MySQL/MariaDB (+ `cryptography`), SQL Server (`pyodbc`), Oracle, IBM Db2 (`clidriver`) | SQL Server needs `brew install unixodbc` + ODBC Driver 18; Access is Windows-only |
| Linux ARM64 | SQLite, PostgreSQL, MySQL/MariaDB (+ `cryptography`), SQL Server (`pyodbc`), Oracle | IBM Db2 (`ibm_db` has no `linux_aarch64` wheel); Access is Windows-only |
| macOS Intel | SQLite, PostgreSQL, MySQL/MariaDB (no `cryptography`), SQL Server (`pyodbc`) | Oracle & `cryptography` (`cryptography` dropped `macosx_x86_64` wheels after `48.0.1`; MySQL 8 `caching_sha2_password` / `sha256_password` require TLS or `mysql_native_password`); IBM Db2 (upstream `libdb2.dylib` requires GCC `libstdc++.6.dylib` symbol missing from macOS); SQL Server needs `brew install unixodbc` + ODBC Driver 18; Access is Windows-only |
| Windows ARM64 | SQLite, MySQL/MariaDB (+ `cryptography`), SQL Server (`pyodbc`), Oracle | PostgreSQL (`psycopg-binary` has no `win_arm64` wheel); IBM Db2 (`ibm_db` has no `win_arm64` wheel) |

### Live verification status (`1.0.1`)

Full `ui-server` workflow tested against disposable databases (`connect`, `save profile`, `reconnect`, `/tables`, `Build` + `ask-on-mutation`, approved `CREATE`/`INSERT`/`SELECT`/`UPDATE`/`DELETE`/`DROP`):

| Engine | Windows x64 | Linux x64 | macOS Apple Silicon | macOS Intel | Linux ARM64 | Windows ARM64 |
| --- | --- | --- | --- | --- | --- | --- |
| SQLite | Passed live | CI smoke | CI smoke (pending runner) | CI smoke | CI smoke | CI smoke |
| PostgreSQL | Passed live | Not verified (1.0.1) | Not verified | Not verified | Not verified | Unsupported |
| MySQL | Passed live (`caching_sha2_password`) | Not verified (1.0.1) | Not verified | Not verified (no `cryptography`) | Not verified | Not verified |
| MariaDB | Passed live | Not verified (1.0.1) | Not verified | Not verified | Not verified | Not verified |
| SQL Server | Passed live (ODBC 18) | Not verified (1.0.1) | Not verified (needs `unixodbc`) | Not verified (needs `unixodbc`) | Not verified | Not verified |
| Oracle | Passed live (disposable Free 23c/26ai, non-privileged user) | Not verified (1.0.1) | Not verified | Unsupported | Not verified | Not verified |
| IBM Db2 | Failed (`SQL1042C`) | Passed live (1.0.0) | Not verified | Unsupported (`libstdc++`) | Unsupported | Unsupported |
| Access | Passed live (64-bit ACE ODBC) | Unsupported | Unsupported | Unsupported | Unsupported | Not verified |

**SQL Server** requires Microsoft ODBC Driver 18 and an ODBC manager (unixODBC
on Linux/macOS). **Access** on Windows x64 requires the corresponding Microsoft
Access Database Engine ODBC driver. **Oracle** uses thin mode. **IBM Db2** needs
the IBM CLI runtime (live-tested on Linux; Windows connection not verified).

Set `UNSQL_DB` to a SQLite file or a database connection locator before
launching. To use several connections, set `UNSQL_CONNECTION_PROFILES` to a
JSON map from profile names to environment variable names and open the picker
with `/connect`. [env.example](env.example) lists configuration options.
Use environment-backed profiles when your server needs connection options
outside the setup form, including remote Oracle and Db2.

Start with a scratch database or a read-only account. Plan mode uses a
read-only policy. Build mode permits changes subject to the database account,
policy, and approval requirements.

## Model configuration

**SQL works immediately.** For natural language, press **F6** or type `/model`.
Choose **Add an AI provider**. Name the profile, enter the API base and paste
a key into the masked field. **F2** fetches available IDs from the provider.
Choose one with Enter, or type the model ID yourself. **Ctrl+S** saves and
selects it. **F4** uses it for this session only.

![The UNSQL provider editor with a blank masked credential field](docs/screenshots/provider-edit.png)

**Ctrl+E** edits a saved profile. **Ctrl+D**, then **Y**, removes it and its
credential. Hosted providers need an HTTPS OpenAI-compatible base. A local
service can use loopback HTTP without a key. Keys go into the OS vault.
Profile names, API bases, model IDs and the last selection stay in local settings.
For existing environment credentials, choose **Environment models**.
See the [provider walkthrough](TUTORIAL.md#models) for troubleshooting.

## Security and privacy

- Start with a database role that can read only the objects you need. Database permissions apply in both workflows. Check `/status` after switching profiles.
- Local SQL and SQLite work without a provider. Natural language can send your prompt and schema context to the selected provider. Use synthetic data for demos. Never put passwords or provider keys in the composer.
- Reopen the model chooser after changing credentials. A saved model name is a preference, and the operating system controls access to saved server credentials.
- Treat reports, CSVs and session transcripts as private data. Review files before sharing. Review SQL and keep a backup before approving a write. Transactional rollback varies by statement and engine.
- A targeted write still needs approval when UNSQL cannot verify the full set of database dependencies, or when cascading foreign keys can change related rows. This applies even in elevated-risk mode.
- The first launch verifies the native archive before extraction. Keep your home directory private. [Release security and review](TUTORIAL.md#security-and-release-checks) explains the checks and their limits.

## Upgrade and troubleshoot

- **Upgrade** with `npm install -g unsql-tui@latest`. Check `unsql --version`.
  Use `npx unsql-tui@latest` to try a new release once.
- **Command missing or old version** — run `npm prefix -g`. Put that directory
  on PATH on Windows, or its `bin` directory on macOS/Linux. Reopen your shell.
  Use `Get-Command unsql -All` or `type -a unsql` to find older launchers.
  If PowerShell blocks scripts, use `npm.cmd` and `unsql.cmd`.
- **First launch fails** — check access to GitHub Releases, the system `tar`
  command and write access to your home directory. For offline installation,
  set `UNSQL_LOCAL_ARCHIVE` to the exact matching release archive. UNSQL rejects
  archives whose digest differs from the value pinned by the npm package.
- **Driver missing** — check the table above. For a Linux desktop, unlock the
  Secret Service keyring to save passwords or use **F4** for a single session.
- **No model** — set the provider environment variable in the same shell,
  restart UNSQL and open `/model`. Use `/help` for local commands.

## Build from source

Install Python 3.11 or newer, uv, and Go 1.27.5 or newer to build from source.

On Windows, open PowerShell in the checkout:

~~~powershell
.\scripts\install-powershell.ps1
unsql
~~~

If PowerShell cannot find `unsql`, add the directory printed by the installer
to your user PATH and reopen PowerShell. On macOS and Linux, build and launch
from the checkout.

~~~sh
uv sync --locked --extra keyring
go -C clients/tui build -o ../../.venv/bin/unsql-tui .
uv run --no-sync unsql
~~~

For a source install, add service detection with `--extra discovery` and drivers with
`uv sync --locked --inexact --extra <driver> --extra keyring`. Extras include
`discovery`, `postgres`, `mysql`, `mssql`, `oracle` and `db2`.

## Releases

Run [Release UNSQL](https://github.com/calebelishajosephb1-svg/UNSQL/actions/workflows/release.yml) manually for a dry
run. The workflow builds native runtimes, verifies checksums and tests
the packed launcher in fresh terminals. Pushing a matching version tag such
as `v1.0.0` enables publication after the gates pass. GitHub Releases include
the npm tarball, platform downloads and `SHA256SUMS`. Reruns verify existing
artifacts and npm integrity before continuing.

Publication also requires the maintainer-reviewed commit SHA recorded in `UNSQL_QUALIFIED_SHA` as a repository Actions variable. A missing review or a different SHA blocks the tag.

For the npm trusted publisher, select this GitHub repository and `release.yml`
with direct publishing enabled. Only the npm job requests OIDC publishing
access. The last jobs verify public npm installs on fresh machines.

## Development

~~~sh
uv sync --locked --extra mcp --extra xlsx --extra postgres
uv run --no-sync pytest -q -m "not real_engine and not live_provider and not release_artifacts"
go -C clients/tui test ./...
python scripts/build_release.py
uv run --no-sync pytest -q -m release_artifacts tests/integration/test_packaging_and_migrations.py
~~~

Live-engine tests use dedicated test targets. The [GitHub workflow](.github/workflows/verify.yml)
contains the build and verification matrix. Windows binaries are unsigned.
Compare downloaded artifacts against the release SHA-256 checksums.

Read the [tutorial and troubleshooting guide](TUTORIAL.md) for the full keyboard reference and a reproducible sample database.

UNSQL is distributed under the [MIT license](LICENSE).
