# UNSQL Architecture Map

This document maps the implemented UNSQL codebase across dialects, adapters, drivers, metadata/introspection, connections, planning, transactions, execution, providers, and the Go TUI.

## 1. Layering and Package Boundaries

Dependencies point inward toward `src/unsql/domain/` (enforced by `tests/contract/test_import_boundaries.py`):

- **Rank 0:** `unsql.domain` (`contracts.py`, `errors.py`, `ids.py`, `redaction.py`, `results.py`, `tickets.py`)
- **Rank 1:** `unsql.events`, `unsql.config`
- **Rank 2:** `unsql.engines`, `unsql.sql`, `unsql.providers`
- **Rank 3:** `unsql.policy`
- **Rank 4:** `unsql.planning`
- **Rank 5:** `unsql.runtime`
- **Rank 6:** `unsql.workflow`, `unsql.ingest`, `unsql.export`, `unsql.extensions`, `unsql.audit`
- **Rank 7:** `unsql.uiserver`, `unsql.mcp`, `unsql.diagnostics`, `unsql.enterprise`
- **Rank 8:** `unsql.testing`

## 2. Dialects and SQL Analysis (`src/unsql/sql/`)

- **Parsing & Splitting (`parser.py`):** `sqlglot`-backed dialect parser (`SUPPORTED_DIALECTS`: `sqlite`, `postgres`, `mysql`, `mariadb`, `oracle`, `duckdb`, `mssql`/`tsql`/`sqlserver`, `db2`, `clickhouse`, `access`, `snowflake`). Handles multi-statement splitting, parameter extraction, and procedural block detection.
- **Static Analysis (`analyzer.py`, `db2_analyzer.py`, `outline_analyzer.py`):** Extracts statement kind, read/write/DDL/drop targets, CTE effects, dynamic SQL, transaction-control statements, and procedural outlines. `db2_analyzer.py` provides deny-by-default whitelist analysis for IBM Db2 where `sqlglot` lacks native dialect support.
- **Procedural Lexers (`src/unsql/sql/lexers/`):** `base.py`, `plpgsql.py`, `plsql.py`, `sqlite_trigger.py` for procedural body inspection (advisory/deny-only per INV-16).
- **Schema Validation (`validator.py`):** Validates referenced objects and columns against `SchemaSnapshot`, plus function/denied-construct TOML catalogs (`functions_*.toml`, `denied_*.toml`).

## 3. Adapters, Drivers, and Capabilities (`src/unsql/engines/`)

All adapters implement `EngineAdapter` (`base.py`) and declare explicit `EngineCapabilities` (`capabilities.py`):

| Target Engine | Adapter Module | Driver | Capability Profile |
|---|---|---|---|
| **SQLite** | `sqlite.py` | `sqlite3` (stdlib) | `SQLITE_CAPABILITIES` (transactional DDL, savepoints, `qmark`/`named`) |
| **PostgreSQL** | `postgres.py` (`PostgresEngineAdapter`) | `psycopg` (`psycopg[binary]`) | `POSTGRES_CAPABILITIES` (transactional DDL, savepoints, `numeric`, `plpgsql`) |
| **Aurora** | Uses `PostgresEngineAdapter` / `MySqlEngineAdapter` | `psycopg` / `PyMySQL` | Aurora PostgreSQL & Aurora MySQL compatibility modes |
| **MySQL** | `mysql.py` (`MySqlEngineAdapter`) | `PyMySQL` | `MYSQL_CAPABILITIES` (no transactional DDL, savepoints, `format`/`pyformat`) |
| **MariaDB** | `mysql.py` (`MySqlEngineAdapter`) | `PyMySQL` | `MARIADB_CAPABILITIES` (no transactional DDL, savepoints, `format`/`pyformat`) |
| **SQL Server** | `mssql.py` (`MssqlEngineAdapter`) | `pyodbc` (ODBC Driver 18) | `MSSQL_CAPABILITIES` (transactional DDL, savepoints, `qmark`) |
| **Oracle** | `oracle.py` (`OracleEngineAdapter`) | `oracledb` (thin mode) | `ORACLE_CAPABILITIES` (no transactional DDL, `preview_rollback_safe=False`, `named`) |
| **IBM Db2** | `db2.py` (`Db2EngineAdapter`) | `ibm_db` / `ibm_db_dbi` | `DB2_CAPABILITIES` (transactional DDL, savepoints, `qmark`) |
| **Microsoft Access** | `access.py` (`AccessEngineAdapter`) | `pyodbc` (ACE/Jet ODBC) | `ACCESS_CAPABILITIES` (no transactional DDL, no savepoints, `qmark`) |
| **Snowflake** | `snowflake.py` (`SnowflakeEngineAdapter`) | Static/surrogate (live connector pending) | `SNOWFLAKE_CAPABILITIES` (no transactional DDL, no savepoints, `qmark`/`numeric`) |

*(Note: `clickhouse.py` and `duckdb.py` also exist in `src/unsql/engines/` from earlier roadmap phases.)*

## 4. Metadata, Introspection, and Connections

- **Connection Context (`domain/contracts.py`):** `ConnectionContext` holds connection ID, `EngineType`, database/schema identity, role, `read_only`, `policy_set_id`, `ConnectionCapabilities`, and `secret_ref` (`env:` or `keyring:`).
- **Config & Secrets (`config/loader.py`, `config/migrations.py`):** Versioned TOML configuration, profile management, and secret reference resolution (`resolve_secret_reference`).
- **Introspection & Drift (`engines/introspection.py`, `engines/drift.py`, `runtime/grounding.py`):** Produces normalized `SchemaSnapshot` (tables, views, columns, constraints, indexes, triggers, routines, sequences, types, materialized views) with deterministic SHA-256 fingerprints and `detect_schema_drift`.
- **Connection Guidance (`engines/guidance.py`):** Generates shell-appropriate native client guidance without exposing credentials.

## 5. Planning, Policy, Transactions, and Execution

- **Routing (`runtime/router.py`, `runtime/commands.py`):** Routes slash commands, direct SQL, educational queries, and natural-language database requests; clarifies ambiguous requests.
- **Planning (`runtime/planner.py`, `runtime/plan_validator.py`, `runtime/dag.py`):** Generates structured `Plan` and `StatementProposal` objects, validates step DAGs, dependencies, and capabilities.
- **Policy & Approvals (`policy/classifier.py`, `evaluator.py`, `modes.py`, `broker.py`, `managed.py`):** Classifies risk (`read`, `bounded_write`, `broad_write`, `structural`, `destructive_structural`, `programmable_definition`, `programmable_execution`, `privileged`, `unknown`), resolves policy rules, enforces modes (`readonly`, `plan`, `build`, etc.), and binds approvals to statement/schema/connection fingerprints.
- **Execution Gateway (`runtime/gateway.py`):** Sole application execution gateway; mints HMAC `ExecutionTicket` (`domain/tickets.py`), logs pre- and post-execution audit events (`events/audit.py`, `events/bus.py`).
- **Transactions, Verification, Repair, Recovery (`runtime/transactions.py`, `verifier.py`, `repair.py`, `cancellation.py`, `recovery.py`, `orchestrator.py`, `state_machine.py`):** Drives the turn and step state machines, selects transaction/savepoint strategy from `EngineCapabilities`, verifies postconditions, runs bounded repair (re-entering analysis and policy), and handles cancellation/resume.
- **Workflow (`src/unsql/workflow/`):** `app_service.py`, `plan_files.py`, `undo.py`, `reports.py`, `sessions.py`, `modes.py`, `safety_net.py`, `unsql_md.py`.

## 6. AI Providers (`src/unsql/providers/`)

- **Contracts & Config (`contracts.py`, `config.py`, `capabilities.py`, `errors.py`):** Provider-neutral messages, structured output schemas, token/cost usage, error taxonomy, and explicit active model selection (no silent fallback).
- **Adapters (`base.py`, `adapters.py`):** Supports Anthropic, OpenAI, OpenRouter, NVIDIA NIM, Gemini, and custom OpenAI-compatible endpoints.
- **Reliability & Validation (`reliability.py`, `validator.py`, `context.py`):** Bounded transient retries with exponential backoff/jitter, circuit breaker, structured JSON extraction/repair (`validate_structured_output`), context budgeting, and mandatory pre-wire redaction (`domain/redaction.py`).

## 7. Terminal UI (`clients/tui/` & `src/unsql/uiserver/`)

- **Python UI Server (`src/unsql/uiserver/server.py`, `protocol.py`, `runner.py`):** Thin local stdio JSON-line server exposing `AppService` to the Go client, keeping all credentials, drivers, and policy decisions in Python.
- **Go Terminal Client (`clients/tui/`):** Built with Charm v2 (`bubbletea/v2`, `bubbles/v2`, `lipgloss/v2`).
  - `main.go` & `session/session.go`: Spawns and communicates with `unsql ui-server` over stdio.
  - `protocol/protocol.go`: Typed protocol frames, hostile-frame/drift guards.
  - `app/`: `model.go`, `screen.go`, `view.go`, `homescreen.go`, `workstation.go`, `grid.go`, `picker.go`, `approval.go`, `clarification.go`, `styles.go`.
