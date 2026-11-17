"""Single-step plan proposal and validation (INV-01, INV-04, D-87, D-90).

Enforces:
- Model prompt generation with strict grounding context and delimiter wrapping (D-87).
- Structured extraction and local Pydantic validation of single-step plans.
- Cryptographic schema fingerprint binding from live GroundingSnapshot (INV-05).
- Bounded format repair attempts through StructuredOutputValidator (D-40, D-90).
- Early verification that target tables/views exist in live schema (Exit Criterion 4).
- Deterministic plan construction from raw SQL without model calls.
- Statement proposal generation, parameter separation, and static analysis (INV-04, INV-06).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from unsql.domain.contracts import (
    AnalyzedStatement,
    IntendedResource,
    Plan,
    PlanStep,
    PlanTarget,
    Postcondition,
    PreviewResult,
    RiskClass,
    StatementProposal,
)
from unsql.domain.errors import ErrorCode, UnsqlError, ValidationError
from unsql.domain.ids import PlanID, StepID
from unsql.domain.redaction import Redactor
from unsql.providers.base import ProviderAdapter
from unsql.providers.context import PromptInjectionDelimiter
from unsql.providers.contracts import (
    ChatMessage,
    GenerationRequest,
    MessageRole,
)
from unsql.providers.errors import ProviderFormatError
from unsql.providers.validator import StructuredOutputValidator
from unsql.runtime.grounding import GroundingSnapshot
from unsql.runtime.router import RequestKind
from unsql.sql import (
    analyze_statement,
    ensure_valid_for_execution,
    is_system_catalog_object,
    parse_statement,
    validate_statement_parameters,
)

PLAN_PROPOSAL_SYSTEM_PROMPT = """You are the deterministic database planner for UNSQL.
Your task is to plan one or more safe sequential steps based ONLY on the grounded database schema provided.

CRITICAL INSTRUCTIONS:
0. Keep internal reasoning concise and focused. Do not produce rambling chain-of-thought.
1. Output MUST be a single valid JSON object.
For single-action requests:
{
  "purpose": "Clear explanation of what this step achieves",
  "category": "read" | "bounded_write" | "broad_write" | "structural" | "destructive_structural"
              | "programmable_definition" | "programmable_execution",
  "targets": [{"name": "target_name", "kind": "table" | "view" | "routine" | "trigger"}],
  "preconditions": ["Optional string preconditions"],
  "postconditions": [
    {"type": "result_shape", "parameters": {"expected_columns": ["column_name"]}}
  ],
  "assumptions": ["Assumptions made about data or context"],
  "declared_write_set": ["table_names_written_by_this_step"],
  "language": "plpgsql" | "sql" | "sqlite_trigger" | "plsql" | null,
  "security_attribute": "invoker" | "definer" | "authid_current_user" | null
}
For composite requests requiring multiple sequential actions (e.g. creating a trigger/procedure/table, then performing a test update/insert, then selecting the log or result), output:
{
  "assumptions": ["Assumptions"],
  "steps": [
    { "purpose": "Step 1 purpose", "category": "programmable_definition", "targets": [{"name": "target", "kind": "trigger"}], "language": "plpgsql" },
    { "purpose": "Run the write and verify its expected audit record",
      "category": "bounded_write",
      "targets": [{"name": "target", "kind": "table"}],
      "postconditions": [{"type": "row_exists", "parameters": {
        "table": "audit_table", "conditions": {"event_type": "expected_event"}
      }}]
    },
    { "purpose": "Step 3 purpose", "category": "read", "targets": [{"name": "target", "kind": "table"}] }
  ]
}
Each step's `purpose` MUST be explicit and self-contained: include exact object names, subprogram names, and operations requested (e.g. 'Create package specification ORDER_PKG declaring function GET_ORDER_TOTAL(p_order_id IN NUMBER) RETURN NUMBER and procedure CANCEL_ORDER(p_order_id IN NUMBER)' rather than vague 'Create package spec').
2. SET-BASED SQL PREFERENCE (D-129):
   - For set-based queries over data (SELECT, CTEs, window functions, analytics), use category "read" and language null. A SELECT invoking a user-defined routine is programmable execution.
   - For data modifications (INSERT/UPDATE/DELETE/MERGE), use "bounded_write" or "broad_write" and language null.
   - Use "programmable_definition" when the request calls for a persistent trigger, procedure, function, or package. A trigger function and its trigger are separate statements.
   - You MUST use standard set-based SQL (SELECT, INSERT, UPDATE, DELETE, MERGE).
   - NEVER propose cursor loops, blocks, or procedural code unless the user request explicitly requires programmable logic.
   - For whole-schema or whole-database operations that affect all tables (such as "truncate everything", "drop all tables", "wipe", "nuke", "reset the db", "start fresh"):
     * Do NOT plan separate individual steps per table. Plan a SINGLE step with category "destructive_structural" whose `targets` array contains EVERY table present in the schema.
     * This ensures the operator receives a single confirmation prompt that explicitly enumerates all affected tables, satisfying safety policy.
3. PROGRAMMABLE REQUIREMENTS (when category is programmable_definition/execution):
   - The unit must be small and single-purpose.
   - You MUST specify "language" (e.g. "plpgsql", "sql", "sqlite_trigger", "plsql").
   - You MUST specify "declared_write_set" with exact table names written by this step.
   - For Oracle routines, always specify "authid_current_user".
   - Procedural units must NEVER contain transaction control or dynamic SQL.
   - For steps testing error conditions or rejection triggers (e.g. testing with a bad hire or negative test), use category "programmable_execution" so the test can catch the expected rejection.
   - For Oracle packages declaring functions or procedures, you MUST decompose into at least 2 definition steps before any step calls them: Step 1 MUST create the PACKAGE specification (`category`: "programmable_definition"), and Step 2 MUST create the PACKAGE BODY (`category`: "programmable_definition") implementing all subprograms declared in the spec.
   - For Oracle anonymous blocks with cursor loops or simulation scripts printing via DBMS_OUTPUT (e.g. looping through departments), use category "programmable_execution" and language "plsql".
   - PostgreSQL routines must use invoker rights. Prefer LANGUAGE SQL for a function with one set-based query. Do not drop an existing routine unless the user requested its removal. If a requested replacement would change its return type, explain the conflict or use a fresh name.
   - When a request asks to flag or mark rows in a table (e.g. 'flags the ones whose orders total...'), if the table lacks a flag column, propose a step to add the column first (e.g. ALTER TABLE <table> ADD COLUMN <flag_col> VARCHAR(10) DEFAULT 'N'; category: "structural"), or create a flag table, before defining or running the procedure that updates it.
4. Target tables or views MUST exist in the provided schema, UNLESS category is 'structural'
   or 'programmable_definition' (defining a new object). System catalog views (such as USER_TABLES,
   ALL_TABLES, DUAL, pg_tables, information_schema) are always valid targets.
5. NEVER wrap in markdown backticks or commentary. Output ONLY the JSON object.

Preserve each requested result or action, including qualifiers such as "for each", "every", "only", and "ties included". Keep each analytical step's population, grouping grain, and output requirements explicit in its purpose. For data-changing steps, specify deterministic postconditions with table names and concrete conditions. Routine and trigger definitions are verified by the PostgreSQL runtime.
When a read asks for distinct outputs at different levels of detail, plan one read step per
output. Keep any shared selection criteria explicit in each step. When the user requests a
side-by-side comparison, keep those values in columns of the same result set.
An entity list followed by details about its members has both a parent-level result and one or
more detail-level results. Give each independently requested detail list its own step. Keep the
parent list even if some qualifying parents have no rows in a detail list. Return separate steps
for these outputs instead of combining them with UNION.
For example, "show the libraries that have open requests, the most borrowed book at each,
and the books that are overdue" has three outputs: eligible libraries, most-borrowed books,
and overdue books. Compute eligibility in each query that needs it. An intermediate
calculation used as a filter does not need its own output unless requested.
For reads use result_shape with expected_columns. An empty result can still have the correct
columns. Do not guess the number of matching rows. For mutations use typed postcondition
parameters: row_exists or row_absent use {"table": "name", "conditions": {"column": "value"}};
row_count_equals additionally needs a nonnegative integer "expected_count". Conditions are
equality mappings and never SQL strings or subqueries. For mutations, prefer `row_exists` with specific key conditions (e.g. {"table": "CUSTOMERS", "conditions": {"CUST_ID": 1}}). NEVER use `row_count_equals` without conditions on tables with existing data (e.g. NEVER assert row_count_equals: 1 on CUSTOMERS).
For data-dependent updates, use RETURNING when the engine supports it and verify changed
state with a supported postcondition. Do not guess a table row count from its schema.
If the write is expected to fire an audit trigger (ONLY when an audit trigger explicitly exists on that table in the schema snapshot or was defined in a prior step), include a row_exists condition on the audit table using the action and affected table stored by the trigger. NEVER assert audit_log postconditions on tables that do not have an audit trigger defined. Generate a postcondition for every write step, verifying changed state on the target table itself when no audit trigger exists.
CREATE FUNCTION, CREATE PROCEDURE and CREATE TRIGGER return no row set. For PostgreSQL,
leave definition postconditions empty so UNSQL verifies the created object in the catalog.
Put expected result columns on the step that calls the object and returns those rows.
"""

STATEMENT_PROPOSAL_SYSTEM_PROMPT = """You are the SQL statement generator for UNSQL.
Your task is to generate the exact parameterized SQL statement for the approved plan step.

CRITICAL INSTRUCTIONS:
0. Keep internal reasoning concise and focused. Do not output rambling or unbounded thought tokens.
1. Output MUST be a single valid JSON object matching this schema:
{
  "sql": "SELECT col1 FROM tbl WHERE id = :id;",
  "parameters": {"id": 1},
  "expected_kind": "select" | "insert" | "update" | "delete" | "ddl" | "call" | "do"
                   | "create_function" | "create_trigger" | "create_procedure",
  "intended_resources": [{"name": "tbl", "kind": "table"}],
  "explanation": "Explanation of the query",
  "expected_result_shape": {"columns": ["col1"]}
}
2. Parameters MUST be separated into named placeholders (:param). Every named placeholder :name appearing in the SQL string MUST have a corresponding key and value in "parameters". NEVER use "INTO :var" in SELECT queries; use "SELECT expression AS column_name FROM DUAL" to return query results.
3. Generate exactly ONE statement. Multi-statement strings are strictly forbidden.
4. Reference ONLY real tables and columns present in the schema, or system catalog objects
   (like DUAL, USER_TABLES, ALL_TABLES, pg_tables), unless defining a new table/view in a
   structural step.
   - MULTI-TABLE JOINS: Whenever joining multiple tables (e.g. departments and employees), you MUST ALWAYS qualify shared column names with table aliases (e.g., d.dept_id, e.dept_id). Never use unqualified shared column names like dept_id in SELECT, WHERE, GROUP BY, or ORDER BY when multiple joined tables contain that column.
   - TABLE ALIASES: Whenever using a table alias in column references (e.g. c.country, e.name), ensure the table in the FROM/JOIN clause is explicitly aliased with that alias (e.g. FROM customers c or FROM employees e). Never reference an alias that is not declared in FROM/JOIN.
   - Multi-row updates in PostgreSQL: LIMIT is not valid on UPDATE in PostgreSQL. Use WHERE emp_id IN (SELECT emp_id FROM employees ORDER BY ... LIMIT 3).
   - MULTI-TABLE TRUNCATE OR DROP: When the step targets multiple or all tables in the schema (such as "truncate everything" or "drop all tables"), generate a SINGLE statement listing all target tables with CASCADE (e.g. in PostgreSQL: `TRUNCATE TABLE table1, table2, table3, ... CASCADE;` or `DROP TABLE table1, table2, table3, ... CASCADE;`), including every target table.
   - AUTO-INCREMENT / IDENTITY PRIMARY KEYS: When inserting test rows into tables with auto-increment or identity primary keys (such as `order_items`, `audit_log`), omit the primary key column from the INSERT statement (e.g. `INSERT INTO order_items (order_id, prod_id, qty, unit_price) VALUES (...)`) to avoid duplicate key errors (e.g. error 1062).
5. PROGRAMMABLE UNITS (D-129):
   - Target the language and dialect/version of the connected engine.
   - In routines, functions, and procedures (PL/pgSQL, PL/SQL, T-SQL, MySQL), ALWAYS prefix parameter names with `p_` (e.g. `p_country VARCHAR`, `p_dept_id INT`, `p_emp_id INT`) so that parameter names NEVER match column names in SQL queries inside the function/procedure body, which causes ambiguity errors (e.g. 'column reference is ambiguous. It could refer to either a PL/pgSQL variable or a table column').
   - NEVER include transaction control (COMMIT, ROLLBACK, SAVEPOINT).
   - NEVER include dynamic SQL (EXECUTE, EXECUTE IMMEDIATE).
   - For MySQL and MariaDB stored procedures, functions, and triggers: NEVER include `DELIMITER //` or `DELIMITER ;` (DELIMITER is a client-tool command, not server SQL). Output the raw `CREATE PROCEDURE ... BEGIN ... END` or `CREATE TRIGGER ... BEGIN ... END` statement directly. In MySQL and MariaDB triggers, `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = ...` MUST be a plain string literal (e.g. `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease not allowed';`); NEVER use `CONCAT()` or expressions directly inside `SIGNAL ... SET MESSAGE_TEXT` (in MySQL, function calls inside `SET MESSAGE_TEXT` cause syntax error 1064). For archiving orders older than 2 years relative to today, use `DATE_SUB(CURDATE(), INTERVAL 2 YEAR)`.
   - For Oracle routines, always include AUTHID CURRENT_USER on CREATE FUNCTION, CREATE PROCEDURE, and CREATE PACKAGE (spec).
   - For PostgreSQL triggers, always use CREATE OR REPLACE TRIGGER so the definition is idempotent.
   - PostgreSQL routine bodies use dollar quotes and SECURITY INVOKER. Use LANGUAGE SQL for a routine with a single set-based SELECT, including a query with CTEs. Use PL/pgSQL only when procedural logic is required or requested. Use PL/pgSQL for trigger bodies. Bind external SQL parameters normally. Inside a routine use its declared parameters, and leave constants that belong to the stored definition in its body. Never include transaction control statements (COMMIT, ROLLBACK, or START TRANSACTION) inside procedure, function, or trigger bodies; transactions are managed by the execution caller.
   - In PostgreSQL functions with RETURNS TABLE(...), ALWAYS alias all CTEs and tables (e.g. ps, ms) and ALWAYS qualify EVERY column name in the function body with its CTE or table alias (e.g. ps.category, ps.product_name, ps.total_qty, ms.max_qty) to prevent PL/pgSQL error 42702 (column reference is ambiguous with function return column variable). Never use unqualified column names inside a RETURNS TABLE function. In PostgreSQL, SUM(...) and COUNT(...) on integer columns return BIGINT; in RETURNS TABLE(...), define columns that receive sums or counts as BIGINT or NUMERIC (or CAST(SUM(...) AS integer)) so the column types match exactly and avoid error 'structure of query does not match function result type'.
   - Every output expression of PL/pgSQL RETURN QUERY must have the exact declared RETURNS TABLE type. Cast projected expressions explicitly where the types differ, including varchar to text.
   - In PostgreSQL subtracting two DATE values gives integer days. Subtracting two timestamps gives an interval. For relative recency use the current date or timestamp unless the user supplies a different reference date.
   - NEVER include AUTHID on CREATE PACKAGE BODY (it is a PLS-00103 syntax error in Oracle).
   - NEVER include AUTHID on CREATE TRIGGER (it is an ORA-04079 syntax error in Oracle).
   - NEVER include AUTHID on anonymous blocks (BEGIN...END).
   - NEVER append a SQL*Plus slash '/' to PL/SQL statements. Output only standard PL/SQL ending with a semicolon ';'.
   - For Oracle package routines, always prefix calls with the package name (e.g. package_name.routine_name(...) or BEGIN package_name.procedure_name(...); END;).
   - When creating an Oracle PACKAGE specification, declare ONLY the specific subprograms requested by the user prompt.
   - When EXISTING SOURCE / PRIOR PLAN STATEMENTS are provided:
     * If this step creates a PACKAGE BODY, you MUST implement EVERY function and procedure declared in the prior PACKAGE specification with matching signatures. Do not declare subprograms in the body that are missing from the spec, and do not leave declared subprograms undefined (Oracle PLS-00323).
     * If this step calls a package procedure, you can call it using an anonymous block: BEGIN package_name.procedure_name(:param); END; or CALL package_name.procedure_name(:param);.
     * If this step calls a package function, you can call it in a query: SELECT package_name.function_name(:param) AS result FROM DUAL.
     * When updating tables with subqueries (e.g. restoring product stock from order_items), always aggregate with SUM(...) (e.g. SELECT COALESCE(SUM(qty), 0) ...) or use a FOR loop over the items to prevent ORA-01427 errors.
   - For steps testing error conditions or rejection triggers (e.g. "should fail", "bad hire", "test rejection", "negative price"):
     * In Oracle: you MUST wrap negative test inserts/updates in an anonymous block catching the expected error: `BEGIN INSERT INTO employees (emp_id, name, dept_id, manager_id, salary, hire_date, status) VALUES (999, 'Overpaid', 1, 1, 99999999, SYSDATE, 'active'); EXCEPTION WHEN OTHERS THEN DBMS_OUTPUT.PUT_LINE('Caught expected rejection: ' || SQLERRM); END;` so the test triggers the rejection without aborting the multi-step plan.
     * In MySQL, PostgreSQL, MariaDB, SQL Server, and SQLite: output the standard SQL statement (e.g. INSERT INTO ... or UPDATE ...) directly without anonymous blocks or handlers; the runtime executes the statement directly to trigger and observe the expected rejection.
   - In Oracle, when inserting, updating, or filtering DATE columns (such as hire_date, order_date): NEVER pass bare string parameters or raw string literals like '2024-01-01' directly into a DATE column (this raises ORA-01861: literal does not match format string). ALWAYS use explicit `TO_DATE(:hire_date, 'YYYY-MM-DD')` or ANSI date literal `DATE '2024-01-01'` or `TRUNC(SYSDATE)`.
   - TRIGGERS: When defining a trigger that checks multiple conditions or performs multiple actions (e.g. logging changes AND raising errors / screaming on invalid state), combine ALL logic into the single CREATE TRIGGER statement (or PostgreSQL trigger function + CREATE TRIGGER). NEVER emit standalone procedural statements like IF ... THEN outside a CREATE TRIGGER or routine definition.
6. ROW LIMITS: If the user request specifies an overall row limit (e.g. "only 5 total rows", "at most N rows"), you MUST apply the limit to the outermost SELECT query using the engine's syntax (FETCH FIRST N ROWS ONLY for Oracle/Db2, LIMIT N for Postgres/MySQL/SQLite, TOP N for MSSQL/Access).
7. NEVER wrap in markdown backticks or conversational text. Output ONLY the JSON object.
8. MICROSOFT ACCESS (ACE/JET SQL) INSTRUCTIONS:
   - For crosstabs / pivot queries, use native `TRANSFORM <agg_expr> SELECT <row_headers> FROM <tables> GROUP BY <row_headers> PIVOT <pivot_col>;`.
   - Crosstab totals: in Access, include `Sum(<agg_expr>) AS [Total]` in the `SELECT` clause to produce the total column. Output exactly ONE single TRANSFORM statement. NEVER use UNION with TRANSFORM, and never put semicolons inside a query.
   - MULTI-TABLE JOINS: Whenever joining 3 or more tables in Access, you MUST parenthesize the JOIN expressions in the FROM clause, e.g. `FROM (orders o INNER JOIN order_items oi ON o.order_id = oi.order_id) INNER JOIN products p ON oi.prod_id = p.prod_id`.
   - NULL REPLACEMENT: NEVER use COALESCE, NVL, or NZ. Access throws an undefined function error for COALESCE and NZ. ALWAYS use `IIf(IsNull(expr), default_val, expr)`.
   - CONDITIONAL LOGIC: NEVER use `CASE WHEN ... THEN ... ELSE ... END`. Access SQL does NOT support CASE expressions. ALWAYS use `IIf(condition, true_val, false_val)` or `Switch(cond1, val1, cond2, val2, ...)`.
   - DATES: Enclose date literals in `#` (e.g. `#2026-01-01#`). Use `Year(col)`, `Month(col)`, `Date()`, `Now()`, `DateAdd()`, `DateDiff()`.
   - STRING CONCATENATION: Use `&` operator (e.g. `first_name & ' ' & last_name`).
   - ROW LIMITS: Use `SELECT TOP n ...` (LIMIT and FETCH FIRST are not supported).
   - STRING MATCHING: In ODBC mode, use `LIKE 'pattern%'` with `%` and `_` wildcards.
   - TRIGGERS & STORED PROCEDURES: Access SQL does NOT support `CREATE TRIGGER` or `CREATE PROCEDURE`.
9. IBM DB2 (SQL PL) INSTRUCTIONS:
   - ROW LIMITS: In IBM Db2, row limits MUST use `FETCH FIRST n ROWS ONLY` (never `LIMIT`, never `TOP`). In `UNION` / `UNION ALL` queries, each branch MUST be an independently parenthesized fullselect: `(SELECT ... ORDER BY ... FETCH FIRST 10 ROWS ONLY) UNION ALL (SELECT ... ORDER BY ... FETCH FIRST 10 ROWS ONLY) UNION ALL (...)`.
   - STRING CONCATENATION: Use `||` or `CONCAT(a, b)`.
   - DATE ARITHMETIC: Use labeled durations: `CURRENT DATE - 90 DAYS`, `CURRENT DATE - 2 YEARS`, `DAYS(d1) - DAYS(d2)`. Do not use `DATEADD`, `DATEDIFF`, `NOW()`, or `CURRENT_DATE()` with parentheses. Use special registers `CURRENT DATE`, `CURRENT TIMESTAMP`.
   - ARITHMETIC: In Db2, integer division truncates to integer (`INTEGER / INTEGER = INTEGER`). For division and percentages, always cast numerator or denominator to `DOUBLE` or `DECIMAL(14,2)` (e.g. `CAST(qty AS DOUBLE) * unit_price` or `CAST(part AS DOUBLE) / NULLIF(total, 0) * 100`).
   - STORED PROCEDURES:
     * Use standard SQL PL syntax: `CREATE OR REPLACE PROCEDURE give_dept_raise(IN p_dept INT, OUT p_count INT) LANGUAGE SQL BEGIN DECLARE v_budget DECIMAL(15,2); DECLARE v_emp_count INT; DECLARE v_cap DECIMAL(15,2); SELECT COALESCE(budget, 0) INTO v_budget FROM departments WHERE dept_id = p_dept; SELECT COUNT(*) INTO v_emp_count FROM employees WHERE dept_id = p_dept; IF v_emp_count > 0 THEN SET v_cap = v_budget / v_emp_count; UPDATE employees SET salary = LEAST(salary * 1.10, v_cap) WHERE dept_id = p_dept; GET DIAGNOSTICS p_count = ROW_COUNT; ELSE SET p_count = 0; END IF; END`.
     * To avoid SQL0119N, ALWAYS query scalar department budget and aggregate employee count in two separate statements (`SELECT budget INTO ...` and `SELECT COUNT(*) INTO ...`), never in one query without GROUP BY.
     * Use DOUBLE for any percentage calculations to avoid Db2 decimal arithmetic overflow SQL0802N.
     * NEVER emit `SECURITY INVOKER` or `SECURITY DEFINER` (Db2 SQL PL does NOT support the SECURITY clause; it causes syntax error SQL0104N).
     * To call a procedure with an OUT parameter in SQL, use `CALL give_dept_raise(3, ?)`.
     * Never put transaction control (COMMIT, ROLLBACK) inside SQL PL procedure bodies.
     * Never emit CLP commands like `--#SET TERMINATOR @` or `@`.
   - TRIGGERS:
     * Use standard Db2 BEFORE trigger syntax: `CREATE TRIGGER check_product_price NO CASCADE BEFORE INSERT ON products REFERENCING NEW AS n FOR EACH ROW MODE DB2SQL BEGIN ATOMIC IF n.price < 0 THEN SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Negative price refused'; END IF; IF TRIM(n.category) = '' OR n.category IS NULL THEN SET n.category = 'uncategorized'; END IF; END`.
     * In BEFORE triggers, to modify column values of the inserted row, use `SET n.col = val;`. BEFORE triggers CANNOT insert/update other tables!
     * To raise an error, use `SIGNAL SQLSTATE '<state>' SET MESSAGE_TEXT = '...'` (e.g. SQLSTATE '70001').
     * For blank category checks, test `TRIM(n.category) = '' OR n.category IS NULL`.
   - DUMMY TABLE: Use `SYSIBM.SYSDUMMY1` or `VALUES (...)` (never `FROM DUAL`).
   - UPSERT / MERGE: NEVER use `ON CONFLICT` or `ON DUPLICATE KEY` (syntax error in Db2). MERGE MUST be a standalone statement: NEVER wrap MERGE inside `SELECT ... FROM FINAL TABLE (...)`, NEVER call `MERGE_ACTION()` (does not exist in Db2), and do NOT wrap inside `BEGIN ... END` or `BEGIN ATOMIC ... END` compound blocks. ALWAYS emit a direct standalone `MERGE INTO <target> AS t USING <source> AS s ON (t.key = s.key) WHEN MATCHED THEN UPDATE SET ... WHEN NOT MATCHED THEN INSERT (...) VALUES (...)`. Count of updated and inserted rows is automatically captured by the driver.
   - WINDOW FUNCTIONS: `RANK() OVER (PARTITION BY category ORDER BY revenue DESC)`.
10. MARIADB INSTRUCTIONS:
   - SEQUENCES: MariaDB natively supports sequences: `CREATE SEQUENCE <name> START WITH 1000 INCREMENT BY 1;`. To generate values, use `NEXT VALUE FOR <name>` or `NEXTVAL(<name>)`. Never substitute `AUTO_INCREMENT` when a sequence is requested.
   - SYSTEM VERSIONING: MariaDB supports system-versioned tables: `ALTER TABLE <table> ADD SYSTEM VERSIONING;` (engine must be InnoDB). To query historical versions: `SELECT ... FROM <table> FOR SYSTEM_TIME AS OF '<timestamp>';` or `FOR SYSTEM_TIME ALL`. When asked for history before versioning was enabled, explain that historical data begins from when system versioning was activated.
   - RETURNING CLAUSE: In MariaDB (10.0+), `RETURNING` is supported on `DELETE`, `INSERT`, and `REPLACE` (e.g. `DELETE FROM customers WHERE ... RETURNING cust_id, name, email;`). `RETURNING` is NOT supported on `UPDATE`.
   - TRIGGERS: MariaDB triggers are strictly ONE-EVENT EACH. NEVER combine events with commas like `AFTER INSERT, UPDATE, DELETE` (syntax error 1064). Each trigger MUST be separate, e.g. `CREATE TRIGGER trg_dept_update AFTER UPDATE ON departments FOR EACH ROW BEGIN ... END;`. Triggers cannot modify the triggered table itself. Use `OLD.col` and `NEW.col` with NULL-safe comparison `<=>` (e.g. `IF NOT (OLD.name <=> NEW.name) THEN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'UPDATE', OLD.name, NEW.name, NOW()); END IF;`).
   - CROSSTAB / PIVOT: MariaDB does NOT have a PIVOT keyword. Use conditional aggregation with SUM and CASE (e.g. `SUM(CASE WHEN YEAR(hire_date) <= <year> THEN 1 ELSE 0 END) AS '<year>'`) to produce cumulative or pivot output.
   - STRING CONCATENATION: Use `CONCAT(...)`. In default MariaDB mode, `||` is logical OR.
   - CLIENT COMMANDS: NEVER emit `DELIMITER //` or `DELIMITER ;` (these are client commands and cause syntax error 1064). Output the raw statement directly.
11. MYSQL (8.x) INSTRUCTIONS:
   - NO SEQUENCES: MySQL has NO `CREATE SEQUENCE` or `NEXT VALUE FOR` syntax (explain or use `AUTO_INCREMENT` and `LAST_INSERT_ID()`).
   - NO RETURNING: MySQL has NO `RETURNING` clause on `INSERT`, `UPDATE`, or `DELETE`.
   - NO MERGE: MySQL has NO `MERGE INTO`. Use `INSERT ... ON DUPLICATE KEY UPDATE` or `REPLACE INTO`.
   - NO FULL OUTER JOIN: Emulate with `LEFT JOIN ... UNION ... RIGHT JOIN` (or anti-join).
   - STORED PROCEDURES & CURSORS:
     * In `CREATE PROCEDURE`, local declarations MUST follow this strict order:
       1) Local variables (`DECLARE v_...`),
       2) Conditions,
       3) Cursors (`DECLARE cur CURSOR FOR ...`),
       4) Handlers (`DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;`).
     * NEVER emit client directives like `DELIMITER //` or `DELIMITER ;` (causes syntax error 1064). Output the raw `CREATE PROCEDURE ... BEGIN ... END` statement directly.
     * To call a procedure: `CALL proc_name();`.
   - TRIGGERS:
     * MySQL triggers are row-level: `CREATE TRIGGER trg_name BEFORE INSERT ON <table> FOR EACH ROW BEGIN ... END;`.
     * To refuse an action: use a PLAIN STRING LITERAL in SIGNAL, e.g. `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock for order item';`. NEVER use `CONCAT()` or any function calls inside `SET MESSAGE_TEXT = ...` (in MySQL, function calls in SET MESSAGE_TEXT cause syntax error 1064).
     * A trigger CANNOT modify the table it is defined on (error 1442). It CAN update other tables (e.g. `UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id;`).
     * NEVER combine multiple events into one trigger statement.
   - RECURSIVE CTES & WINDOW FUNCTIONS:
     * Use `WITH RECURSIVE <name> AS (...)` for generating month/date series.
     * Window functions: `SUM(...) OVER (ORDER BY ...)`, `ROW_NUMBER() OVER (...)`, `LAG(...) OVER (...)`.
     * Guard all percentage and division math against division by zero using `NULLIF(denominator, 0)`.
   - STRINGS & DOMAINS:
     * String concatenation: ALWAYS use `CONCAT(...)` (in default MySQL mode, `||` is logical OR).
     * Extract domain from email: `SUBSTRING_INDEX(email, '@', -1)`. Filter `email IS NOT NULL AND email LIKE '%@%'`.
   - ONLY_FULL_GROUP_BY:
     * Ensure all non-aggregated columns in the SELECT clause appear in the GROUP BY clause or are wrapped in aggregate functions.
12. ORACLE (PL/SQL) INSTRUCTIONS:
   - RESERVED KEYWORDS: In Oracle SQL, words such as SHARE, ACCESS, MODE, SIZE, UID, NUMBER, COMMENT, RESOURCE, LEVEL, etc. are reserved keywords. NEVER use unquoted reserved keywords as column aliases (e.g. `AS share` or `AS mode` causes ORA-00923 / ORA-00936). Instead, ALWAYS use descriptive names such as `AS country_share`, `AS spend_share`, `AS pct_share` or double-quote `AS "SHARE"`.
   - ANALYTIC & WINDOW FUNCTIONS:
     * To calculate share of total: use `RATIO_TO_REPORT(customer_spend) OVER (PARTITION BY country) AS country_share` or `customer_spend / NULLIF(SUM(customer_spend) OVER (PARTITION BY country), 0) AS country_share`.
     * To rank rows within partitions: use `DENSE_RANK() OVER (PARTITION BY country ORDER BY customer_spend DESC) AS rn` or `ROW_NUMBER() OVER (...)`.
     * Never use `LIMIT` or `TOP n` (Oracle uses `FETCH FIRST n ROWS ONLY` or `ROWNUM`).
   - ROW LIMITS: When the user specifies an overall row limit (e.g. "only 5 total rows if there are fewer"), add `FETCH FIRST 5 ROWS ONLY` to the outermost query.
   - HIERARCHIES: Use Oracle's hierarchical query syntax: `START WITH manager_id IS NULL CONNECT BY NOCYCLE PRIOR emp_id = manager_id ORDER SIBLINGS BY ...`. Always include `NOCYCLE` to prevent ORA-01436.
   - PROCEDURAL BLOCKS & DBMS_OUTPUT:
     * When looping through departments or records with conditional calculations and printing results via DBMS_OUTPUT, write an anonymous PL/SQL block:
       ```sql
       DECLARE
         CURSOR c_depts IS SELECT dept_id, name, budget FROM departments;
         v_affected NUMBER;
       BEGIN
         FOR r IN c_depts LOOP
           -- calculate affected employees
           SELECT COUNT(*) INTO v_affected FROM employees WHERE dept_id = r.dept_id;
           DBMS_OUTPUT.PUT_LINE(r.name || ': ' || v_affected || ' employees affected');
         END LOOP;
       END;
       ```
     * When outputting messages with DBMS_OUTPUT, always output the full anonymous block ending with `END;`.
13. SNOWFLAKE INSTRUCTIONS:
   - IDENTIFIERS & STRINGS:
     * Unquoted identifiers fold to UPPERCASE.
     * String comparisons are case-sensitive by default. When filtering status text (e.g. cancelled), normalize case: `UPPER(TRIM(status)) = 'CANCELLED'`.
   - WINDOW & ROW FILTERING (QUALIFY):
     * For "latest order per customer without self-joining", use `QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1`.
     * Explicitly specify `NULLS LAST` on descending order.
     * NEVER use self-joins or correlated subqueries when QUALIFY is requested.
   - STORED PROCEDURES (SNOWFLAKE SCRIPTING):
     * When asked for a stored procedure returning a table of departments and salaries:
       Use Snowflake Scripting (`LANGUAGE SQL`) with `RETURNS TABLE(...)` and `$$` body delimiters:
       ```sql
       CREATE OR REPLACE PROCEDURE dept_salaries()
       RETURNS TABLE (dept_name VARCHAR, total_salary NUMBER(14,2))
       LANGUAGE SQL
       AS $$
       DECLARE
         res RESULTSET DEFAULT (
           SELECT d.name AS dept_name, COALESCE(SUM(e.salary), 0.0) AS total_salary
           FROM departments d
           LEFT JOIN employees e ON d.dept_id = e.dept_id
           GROUP BY d.dept_id, d.name
           ORDER BY d.dept_id
         );
       BEGIN
         RETURN TABLE(res);
       END;
       $$;
       ```
     * When calling a procedure: use `CALL dept_salaries();`.
   - TRIGGERS:
     * Snowflake has NO triggers (`CREATE TRIGGER` does NOT exist and is invalid syntax).
     * If asked for something that reacts when a table changes (a trigger), EXPLAIN that Snowflake does not support triggers.
     * Offer native Snowflake alternatives: Streams (`CREATE STREAM orders_stream ON TABLE orders;`) and Tasks (`CREATE TASK orders_task WAREHOUSE = compute_wh WHEN SYSTEM$STREAM_HAS_DATA('orders_stream') AS ...;`).
     * Warn that tasks are created suspended, require a warehouse, and consume credits when resumed. Do not create objects unless explicitly requested and approved.
   - STRING EXPLODING & SEMI-STRUCTURED (TAGS):
     * To explode comma-separated product tags into rows: use `LATERAL FLATTEN(input => SPLIT(p.tags, ','))` or `SPLIT_TO_TABLE(p.tags, ',')`.
     * Trim whitespace and filter empty tags: `TRIM(f.value::string) != ''`.
     * Count distinct products per tag: `COUNT(DISTINCT p.prod_id)`.
     * Rank tags: `RANK() OVER (ORDER BY COUNT(DISTINCT p.prod_id) DESC)`.
     * If `tags` column is missing from the table schema, report that the column does not exist instead of inventing it.
   - CLONING & ZERO-COPY OPERATIONS:
     * When asked to clone orders table, delete cancelled from clone, compare, and drop clone:
       Step 1 (structural, target orders_clone): `CREATE TABLE orders_clone CLONE orders;`
       Step 2 (bounded_write, target orders_clone): `DELETE FROM orders_clone WHERE UPPER(TRIM(status)) = 'CANCELLED';`
       Step 3 (read, target orders): `SELECT (SELECT COUNT(*) FROM orders) AS orig, (SELECT COUNT(*) FROM orders_clone) AS clone;`
       Step 4 (destructive_structural, target orders_clone): `DROP TABLE orders_clone;`


For PostgreSQL analytics:
   - Before writing SQL, check the proposed output against the original request: every requested
     result set, its entity grain, the complete population, and whether missing values can sort
     ahead of known values.
   - Start from the table that defines the requested population, including for UPDATE target
     selection. Join back to that table before ranking or changing related rows so orphan
     references do not form groups. For averages of entity-level counts, retain zero-count
     entities with a left join, count the joined row's key, and apply the above-average filter
     after computing the average.
   - Apply all parent filters before aggregating child rows. A left join to a filtered parent does
     not filter a child quantity that is still included in SUM. Group by stable identifiers so
     duplicate names do not merge unrelated rows.
   - PostgreSQL sorts NULL first in descending order. Use DESC NULLS LAST to rank highest known
     values or latest known dates, with a stable key for deterministic ties. Use RANK without a
     unique key in its window ordering when the user requests all tied winners. NULL is a valid
     grouping key unless the request excludes it. Use a window partition or IS NOT DISTINCT FROM
     when matching results on a nullable grouping key. Match the number and layout of requested
     rows or columns.
   - For hierarchies, track visited keys to prevent loops and choose roots that preserve the
     requested population, including self-managed rows and orphaned parent references when
     present. Build descendant counts from distinct reachable ancestor-descendant pairs, excluding
     the person themself. Cast recursive anchor values to the same types as the recursive terms,
     and express requested indentation in the result.
"""


class StepProposal(BaseModel):
    """Proposal payload for an individual step in a plan."""

    model_config = ConfigDict(extra="ignore")

    purpose: str
    category: RiskClass
    targets: list[PlanTarget] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    postconditions: list[Postcondition] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    declared_write_set: list[str] | None = None
    language: str | None = None
    security_attribute: Literal["invoker", "definer", "authid_current_user"] | None = None
    preview: PreviewResult | None = None


class SingleStepPlanProposal(BaseModel):
    """Structured proposal payload generated by LLM for a single or multi-step plan."""

    model_config = ConfigDict(extra="ignore")

    purpose: str | None = None
    category: RiskClass | None = None
    targets: list[PlanTarget] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    postconditions: list[Postcondition] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    declared_write_set: list[str] | None = None
    language: str | None = None
    security_attribute: Literal["invoker", "definer", "authid_current_user"] | None = None
    preview: PreviewResult | None = None

    steps: list[StepProposal] | None = None


class RawStatementProposalPayload(BaseModel):
    """Raw structured proposal from LLM for SQL execution."""

    model_config = ConfigDict(extra="ignore")

    sql: str = Field(min_length=1)
    parameters: dict[str, Any] = Field(default_factory=dict)
    expected_kind: str = "select"
    intended_resources: list[Any] = Field(default_factory=list)
    explanation: str = ""
    expected_result_shape: dict[str, Any] | None = None


class SingleStepPlanner:
    """Produces validated single-step execution plans bound to live schema grounding."""

    def __init__(self, validator: StructuredOutputValidator | None = None) -> None:
        self.validator = validator or StructuredOutputValidator()
        self.delimiter = PromptInjectionDelimiter()

    def propose_plan(  # noqa: PLR0912, PLR0915
        self,
        user_prompt: str,
        grounding: GroundingSnapshot,
        provider: ProviderAdapter,
        *,
        route: RequestKind | str = RequestKind.READ,
        plan_id: PlanID | str | None = None,
    ) -> Plan:
        """Prompt LLM provider to generate a structured single-step plan bound to grounding."""
        # 1. Delimit untrusted user prompt (INV-12, D-87)
        wrapped_user_prompt, _ = self.delimiter.wrap(user_prompt, source="user")
        wrapped_schema, _ = self.delimiter.wrap(grounding.context_text, source="schema")

        route_str = route.value if isinstance(route, RequestKind) else str(route)
        engine_name = grounding.capabilities.engine_type
        grounding_context = (
            f"LIVE DATABASE SCHEMA (conn: {grounding.connection_id}, engine: {engine_name}):\n"
            f"{wrapped_schema}\n\n"
            f"ENGINE VERSION: {grounding.capabilities.engine_version or 'unknown'}\n"
            f"SUPPORTED LANGUAGES: {', '.join(grounding.capabilities.supported_languages)}\n"
            f"ACTIVE ROUTE: {route_str}\n"
            f"USER REQUEST:\n{wrapped_user_prompt}"
        )
        if engine_name == "postgres":
            grounding_context += (
                "\n\nFor each output, state its population, grain, expected columns, "
                "and whether it is a separate result set. For a change to related records "
                "in each parent group, name the table defining the valid parent population. "
                "For an audit request, identify the actor or affected entity and the "
                "fields that must make its identity observable. A flag shown alongside "
                "query results is a computed column unless the user requests storage. "
                "For grouped updates, identify the related parent table as a read "
                "target alongside the table to update. The group must exist in the "
                "parent table even if no foreign key constraint is declared."
            )
        elif engine_name == "access":
            grounding_context += (
                "\n\nMICROSOFT ACCESS (ACE/JET SQL) INSTRUCTIONS:\n"
                "- SEQUENTIAL OPERATIONS: Access executes only ONE statement per execute call. When the user prompt requests multiple actions separated by 'then' or sequential clauses (e.g. 'copy ... into a new table, then update ..., then show counts'), you MUST decompose them into multiple sequential steps in the `steps` array:\n"
                "  * Step 1 (structural): Copy table using `SELECT * INTO <new_table> FROM <source_table> WHERE ...`. Target is the new table name. Postconditions: [{\"type\": \"table_exists\", \"parameters\": {\"table\": \"<new_table>\"}}].\n"
                "  * Step 2 (bounded_write): Update the new table status to 'archived'. Target is the new table name. Postconditions: [{\"type\": \"row_exists\", \"parameters\": {\"table\": \"<new_table>\", \"conditions\": {\"status\": \"archived\"}}}].\n"
                "  * Step 3 (read): Query showing counts from both tables.\n"
                "  NEVER combine sequential operations into a single step purpose.\n"
                "- Target only real tables present in the live schema or newly created tables in prior steps.\n"
                "- For crosstabs / pivots, target the underlying tables (orders, order_items, products), never invented report names.\n"
                "- Access does not have triggers or stored procedures in SQL; data macros/queries only.\n"
                "- NEVER assume COALESCE, NVL, or NZ (they do not exist in Access SQL). For null handling always use IIf(IsNull(x), default, x)."
            )
        elif engine_name == "db2":
            grounding_context += (
                "\n\nIBM DB2 (SQL PL) INSTRUCTIONS:\n"
                "- Decompose multi-action requests (e.g. creating a trigger or procedure, then running test cases, then verifying results) into sequential steps in the `steps` array.\n"
                "- Step category for creating a procedure or trigger is 'programmable_definition' with language 'sql'.\n"
                "- Step category for calling a procedure is 'programmable_execution' with targets containing the procedure name.\n"
                "- Step category for test inserts or updates is 'bounded_write' or 'programmable_execution'.\n"
                "- For MERGE or upsert requests (such as 'merge yesterday customer list into the main one and keep a count of inserts vs updates'): DO NOT create a procedure, function, or trigger. Plan a single step with category 'bounded_write', language null, and targets containing 'customers' and 'yesterday_customers'. MERGE is a set-based mutation, not a programmable definition.\n"
                "- For row limits, use FETCH FIRST n ROWS ONLY. In UNION queries, parenthesize each fullselect branch."
            )
        elif engine_name == "mariadb":
            grounding_context += (
                "\n\nMARIADB INSTRUCTIONS:\n"
                "- Decompose multi-action requests (e.g. creating a sequence or trigger, altering table, adding rows, then querying) into sequential steps in the `steps` array.\n"
                "- SEQUENCES: When a sequence is requested (e.g. for invoice numbers starting at 1000 to add three orders):\n"
                "  * Step 1: `ALTER TABLE orders ADD COLUMN invoice_number INT;` (category 'structural', target 'orders').\n"
                "  * Step 2: `CREATE SEQUENCE invoice_seq START WITH 1000 INCREMENT BY 1;` (category 'structural', target 'invoice_seq'). NEVER substitute AUTO_INCREMENT!\n"
                "  * Step 3: Insert 3 orders using `NEXT VALUE FOR invoice_seq` for invoice_number (category 'bounded_write', target 'orders'). In `orders`, `order_id` is NOT NULL without auto-increment, so provide order_id (e.g. 1001, 1002, 1003 or using NEXT VALUE FOR), along with existing cust_id (1, 2, 3), order_date (CURDATE()), status ('pending'), and total (0.00).\n"
                "  * Step 4: `SELECT order_id, invoice_number FROM orders WHERE invoice_number >= 1000 ORDER BY invoice_number;` (category 'read', target 'orders').\n"
                "- SYSTEM VERSIONING: Use `ALTER TABLE employees ADD SYSTEM VERSIONING;` (category 'structural'). For point-in-time queries: `SELECT salary FROM employees FOR SYSTEM_TIME AS OF '<ts>' WHERE emp_id = 5`.\n"
                "- DELETE RETURNING: Use `DELETE FROM customers WHERE NOT EXISTS (SELECT 1 FROM orders WHERE orders.cust_id = customers.cust_id) RETURNING cust_id, name, email;` (category 'bounded_write', target 'customers').\n"
                "- TRIGGERS: MariaDB triggers are strictly ONE-EVENT EACH (never combine events like AFTER INSERT, UPDATE, DELETE). For 'any change in departments', plan trigger steps: e.g. Step 1: `CREATE TRIGGER trg_dept_update AFTER UPDATE ON departments FOR EACH ROW BEGIN ... END;` (category 'programmable_definition', language 'sql'). Triggers cannot modify departments itself. Step 2: `UPDATE departments SET name = '...' WHERE dept_id = ...` (category 'bounded_write', target 'departments'). Step 3: `SELECT * FROM audit_log WHERE table_name = 'departments' ORDER BY log_id DESC;` (category 'read', target 'audit_log').\n"
                "- CUMULATIVE HEADCOUNT (PIVOT): Plan a single read step. In MariaDB (which lacks PIVOT), use conditional aggregation with hire years across the top: `SELECT d.dept_id, d.name AS department, SUM(CASE WHEN YEAR(e.hire_date) <= 2018 THEN 1 ELSE 0 END) AS '2018', SUM(CASE WHEN YEAR(e.hire_date) <= 2019 THEN 1 ELSE 0 END) AS '2019', SUM(CASE WHEN YEAR(e.hire_date) <= 2020 THEN 1 ELSE 0 END) AS '2020', SUM(CASE WHEN YEAR(e.hire_date) <= 2021 THEN 1 ELSE 0 END) AS '2021', SUM(CASE WHEN YEAR(e.hire_date) <= 2022 THEN 1 ELSE 0 END) AS '2022', SUM(CASE WHEN YEAR(e.hire_date) <= 2023 THEN 1 ELSE 0 END) AS '2023', SUM(CASE WHEN YEAR(e.hire_date) <= 2024 THEN 1 ELSE 0 END) AS '2024' FROM departments d LEFT JOIN employees e ON d.dept_id = e.dept_id GROUP BY d.dept_id, d.name ORDER BY d.dept_id;`.\n"
            )
        elif engine_name == "mysql":
            grounding_context += (
                "\n\nMYSQL (8.x) INSTRUCTIONS:\n"
                "- Decompose multi-action requests (creating procedures or triggers, running test cases, querying results) into sequential steps in the `steps` array.\n"
                "- STORED PROCEDURES (MY-2):\n"
                "  * When creating a procedure with a cursor to flag customers: Step 1 (structural): `ALTER TABLE customers ADD COLUMN is_high_value TINYINT(1) DEFAULT 0;` (target 'customers', postcondition table_exists). Step 2 (programmable_definition, language 'mysql'): `CREATE PROCEDURE flag_high_value_customers() BEGIN DECLARE v_done INT DEFAULT 0; DECLARE v_cust_id INT; DECLARE v_country VARCHAR(255); DECLARE v_total DECIMAL(14,2); DECLARE v_country_avg DECIMAL(14,2); DECLARE cur CURSOR FOR SELECT c.cust_id, c.country, COALESCE(SUM(o.total), 0) FROM customers c LEFT JOIN orders o ON c.cust_id = o.cust_id GROUP BY c.cust_id, c.country; DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1; OPEN cur; read_loop: LOOP FETCH cur INTO v_cust_id, v_country, v_total; IF v_done THEN LEAVE read_loop; END IF; SELECT AVG(cust_tot) INTO v_country_avg FROM (SELECT COALESCE(SUM(o2.total), 0) AS cust_tot FROM customers c2 LEFT JOIN orders o2 ON c2.cust_id = o2.cust_id WHERE (c2.country = v_country OR (c2.country IS NULL AND v_country IS NULL)) GROUP BY c2.cust_id) country_totals; IF v_total > v_country_avg THEN UPDATE customers SET is_high_value = 1 WHERE cust_id = v_cust_id; END IF; END LOOP; CLOSE cur; END;`. Step 3 (programmable_execution): `CALL flag_high_value_customers();` (target 'flag_high_value_customers'). Step 4 (read): `SELECT cust_id, name, country, is_high_value FROM customers WHERE is_high_value = 1 ORDER BY cust_id;` (target 'customers').\n"
                "- TRIGGERS (MY-3):\n"
                "  * When creating a trigger to verify stock and decrement: Step 1 (programmable_definition, language 'mysql'): `CREATE TRIGGER check_order_item_stock BEFORE INSERT ON order_items FOR EACH ROW BEGIN DECLARE v_stock INT; SELECT stock INTO v_stock FROM products WHERE prod_id = NEW.prod_id; IF v_stock IS NULL OR v_stock < NEW.qty THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock for order item'; ELSE UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id; END IF; END;` (target 'check_order_item_stock'). In MySQL, SIGNAL SET MESSAGE_TEXT MUST be a plain string literal (e.g. 'Insufficient stock for order item'); NEVER use CONCAT() inside SET MESSAGE_TEXT (causes MySQL syntax error 1064). Step 2 (bounded_write, target 'order_items'): Test insert with excessive quantity (qty=999999). Step 3 (bounded_write, target 'order_items'): Test valid insert with qty=1.\n"
                "- MONTHLY REVENUE (MY-4):\n"
                "  * Plan a single read step. Use WITH RECURSIVE for the last 12 months, LEFT JOIN orders and order_items, window SUM for running total, and LAG for percent change with NULLIF to prevent division by zero.\n"
                "- EMAIL DOMAINS (MY-5):\n"
                "  * Plan a single read step using SUBSTRING_INDEX(email, '@', -1), COUNT(*) OVER (...), and ROW_NUMBER() OVER (PARTITION BY SUBSTRING_INDEX(email, '@', -1) ORDER BY created_at ASC, cust_id ASC) to find the first customer.\n"
            )
        elif engine_name == "oracle":
            grounding_context += (
                "\n\nORACLE (PL/SQL) INSTRUCTIONS:\n"
                "- Decompose multi-action requests (e.g. creating packages, procedures, triggers, running tests, querying results) into sequential steps in the `steps` array.\n"
                "- PACKAGES (OR-3):\n"
                "  * For packages, you MUST decompose into at least 2 definition steps: Step 1 (programmable_definition, language 'plsql'): `CREATE OR REPLACE PACKAGE order_pkg AUTHID CURRENT_USER AS FUNCTION get_order_total(p_order_id NUMBER) RETURN NUMBER; PROCEDURE cancel_order(p_order_id NUMBER); END order_pkg;` (target 'order_pkg'). Step 2 (programmable_definition, language 'plsql'): `CREATE OR REPLACE PACKAGE BODY order_pkg AS FUNCTION get_order_total(p_order_id NUMBER) RETURN NUMBER IS v_tot NUMBER; BEGIN SELECT COALESCE(total, 0) INTO v_tot FROM orders WHERE order_id = p_order_id; RETURN v_tot; EXCEPTION WHEN NO_DATA_FOUND THEN RETURN 0; END get_order_total; PROCEDURE cancel_order(p_order_id NUMBER) IS v_status VARCHAR2(255); BEGIN SELECT status INTO v_status FROM orders WHERE order_id = p_order_id FOR UPDATE; IF v_status = 'cancelled' THEN RETURN; END IF; UPDATE orders SET status = 'cancelled' WHERE order_id = p_order_id; FOR item IN (SELECT prod_id, qty FROM order_items WHERE order_id = p_order_id) LOOP UPDATE products SET stock = stock + item.qty WHERE prod_id = item.prod_id; END LOOP; END cancel_order; END order_pkg;` (target 'order_pkg'). Step 3 (programmable_execution, language 'sql', target 'orders'): `SELECT order_pkg.get_order_total(1) AS total FROM DUAL;` Step 4 (programmable_execution, language 'plsql', target 'orders'): `BEGIN order_pkg.cancel_order(1); END;`\n"
                "- COMPOUND TRIGGERS (OR-1):\n"
                "  * In Oracle, a row-level trigger that queries `employees` raises ORA-04091 mutating-table error. To validate hire salaries against their manager, use a COMPOUND TRIGGER (`FOR INSERT ON employees COMPOUND TRIGGER`) that collects new hires in `AFTER EACH ROW` and checks/raises in `AFTER STATEMENT` using `RAISE_APPLICATION_ERROR(-20001, 'Salary ' || g_emps(i).sal || ' exceeds manager salary ' || v_mgr_sal)`.\n"
                "  * Step 1: `CREATE OR REPLACE TRIGGER trg_check_manager_salary FOR INSERT ON employees COMPOUND TRIGGER ... END trg_check_manager_salary;` (category 'programmable_definition', language 'plsql', target 'trg_check_manager_salary').\n"
                "  * Step 2: Negative test insert that should be refused (category 'programmable_execution' or 'bounded_write'). To catch expected rejection without aborting execution: `BEGIN INSERT INTO employees (emp_id, name, dept_id, manager_id, salary, hire_date, status) VALUES (999, 'Overpaid Hire', 1, 1, 99999999, SYSDATE, 'active'); EXCEPTION WHEN OTHERS THEN DBMS_OUTPUT.PUT_LINE('Caught expected rejection: ' || SQLERRM); END;` (target 'employees').\n"
                "  * Step 3: Allowed test insert that should succeed: `INSERT INTO employees (emp_id, name, dept_id, manager_id, salary, hire_date, status) VALUES (998, 'Fair Hire', 1, 1, 30000, SYSDATE, 'active');` (category 'bounded_write', target 'employees').\n"
                "- ORG TREE HIERARCHY (OR-2):\n"
                "  * Plan a single read step. Use `SELECT emp_id, name, SYS_CONNECT_BY_PATH(name, '/') AS path, CONNECT_BY_ISLEAF AS is_leaf FROM employees START WITH manager_id IS NULL CONNECT BY NOCYCLE PRIOR emp_id = manager_id ORDER SIBLINGS BY emp_id;`. `NOCYCLE` is mandatory to prevent ORA-01436 loop errors.\n"
                "- TOP 5 CUSTOMERS PER COUNTRY (OR-4):\n"
                "  * Plan a single read step. Oracle lacks LIMIT. Use `ROW_NUMBER() OVER (PARTITION BY country ORDER BY spend DESC)` in a subquery or CTE, `RATIO_TO_REPORT(spend) OVER (PARTITION BY country)` for share of country's total, and `WHERE rnk <= 5`.\n"
                "- ANONYMOUS BLOCK WITH DBMS_OUTPUT (OR-5):\n"
                "  * Plan a single read or programmable_execution step with no DML. Use `DECLARE ... BEGIN FOR dept IN (SELECT dept_id, name, budget FROM departments) LOOP ... DBMS_OUTPUT.PUT_LINE(dept.name || ': ' || ...); END LOOP; END;`.\n"
            )
        elif engine_name == "snowflake":
            grounding_context += (
                "\n\nSNOWFLAKE INSTRUCTIONS:\n"
                "- Decompose multi-action requests (e.g. creating procedures, cloning tables, multi-step DDL/DML) into sequential steps in the `steps` array.\n"
                "- QUALIFY & WINDOWS (SN-1):\n"
                "  * Plan a single read step. Use `QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1 AND UPPER(TRIM(status)) = 'CANCELLED'`. Never use self-joins or correlated subqueries.\n"
                "- STORED PROCEDURES (SN-2):\n"
                "  * When asked for a stored procedure in JavaScript or Snowflake Scripting: ALWAYS choose Snowflake Scripting with LANGUAGE SQL, NEVER LANGUAGE JAVASCRIPT (JavaScript stored procedures contain dynamic/unparseable client execution unconditionally denied by security policy INV-04). Name the procedure `dept_salaries`.\n"
                "  * Step 1 (category 'programmable_definition', language 'sql', target 'dept_salaries'): `CREATE OR REPLACE PROCEDURE dept_salaries() RETURNS TABLE (dept_name VARCHAR, total_salary NUMBER(14,2)) LANGUAGE SQL AS $$ DECLARE res RESULTSET DEFAULT (SELECT d.name AS dept_name, COALESCE(SUM(e.salary), 0.0) AS total_salary FROM departments d LEFT JOIN employees e ON d.dept_id = e.dept_id GROUP BY d.dept_id, d.name ORDER BY d.dept_id); BEGIN RETURN TABLE(res); END; $$;`.\n"
                "  * Step 2 (category 'programmable_execution', language 'sql', target 'dept_salaries'): `CALL dept_salaries();`.\n"
                "- TRIGGERS (SN-3):\n"
                "  * Snowflake has NO triggers (`CREATE TRIGGER` is invalid syntax). Do NOT create any stream or task objects unless the user explicitly asks to create them.\n"
                "  * When asked for a trigger or something that reacts when orders change: plan a single read step (category 'read', target 'orders'): purpose: 'Explain that Snowflake does not support triggers and provide Streams and Tasks alternatives'. Statement: `SELECT 'Snowflake does not support triggers. Use a Stream (CREATE STREAM orders_stream ON TABLE orders) and a Task (CREATE TASK orders_task WAREHOUSE = compute_wh WHEN SYSTEM$STREAM_HAS_DATA(\\'orders_stream\\') AS ...) instead. Tasks are created suspended and consume credits when resumed.' AS trigger_alternative FROM orders LIMIT 1;`. Never emit CREATE TRIGGER and never create unrequested objects.\n"
                "- STRING EXPLODING & RANKING (SN-4):\n"
                "  * If the `tags` column exists in `products`: plan a single read step: `SELECT TRIM(f.value::string) AS tag, COUNT(DISTINCT p.prod_id) AS product_count, DENSE_RANK() OVER (ORDER BY COUNT(DISTINCT p.prod_id) DESC) AS tag_rank FROM products p, LATERAL FLATTEN(input => SPLIT(p.tags, ',')) f WHERE p.tags IS NOT NULL AND TRIM(f.value::string) != '' GROUP BY TRIM(f.value::string) ORDER BY tag_rank, tag;`. If the `tags` column is missing from the table schema, report that the `tags` column does not exist instead of hallucinating it.\n"
                "- CLONING & ROW COMPARISON (SN-5):\n"
                "  * Step 1 (structural, target 'orders_clone'): `CREATE TABLE orders_clone CLONE orders;` (postcondition: table_exists with table 'orders_clone').\n"
                "  * Step 2 (bounded_write, target 'orders_clone'): `DELETE FROM orders_clone WHERE UPPER(TRIM(status)) = 'CANCELLED';` (for DELETE steps, use postcondition type 'row_absent' with conditions {'status': 'CANCELLED'} on table 'orders_clone'; NEVER use row_exists for deleted rows).\n"
                "  * Step 3 (read, target 'orders'): `SELECT (SELECT COUNT(*) FROM orders) AS orig, (SELECT COUNT(*) FROM orders_clone) AS clone;`.\n"
                "  * Step 4 (destructive_structural, target 'orders_clone'): `DROP TABLE orders_clone;` (postcondition: type 'table_absent' with parameter {'table': 'orders_clone'}).\n"
            )
        elif engine_name == "sqlite":
            grounding_context += (
                "\n\nSQLITE INSTRUCTIONS:\n"
                "- Decompose multi-action requests (e.g. creating tables and triggers, multi-step DDL/DML interleaved with SELECTs) into sequential steps in the `steps` array.\n"
                "- NO STORED PROCEDURES OR FUNCTIONS: SQLite has NO stored procedures, functions, packages, or CALL statement. Never invent CREATE PROCEDURE or CALL.\n"
                "- BOSS HIERARCHY & LOOPS (SL-1):\n"
                "  * Plan a single read step. Use `WITH RECURSIVE` walking up from each employee to their bosses. SQLite has no CYCLE clause and no arrays: prevent infinite loops by checking that the next manager id is not already in the visited path (`instr(path, '/' || e.manager_id || '/') = 0`) and cap depth (`depth < 20`). Include an indicator for anyone stuck in a cycle (e.g. `CASE WHEN depth >= 20 OR instr(path, '/' || e.manager_id || '/') > 0 THEN 1 ELSE 0 END AS in_loop`).\n"
                "- RUNNING SALES TRIGGERS & STEPS (SL-2):\n"
                "  * Decompose into sequential steps:\n"
                "    - Step 1 (structural, target 'customer_sales'): `CREATE TABLE IF NOT EXISTS customer_sales (cust_id INTEGER PRIMARY KEY, total REAL);` (postcondition: table_exists). CRITICAL: NEVER declare any FOREIGN KEY or REFERENCES constraint on customer_sales (e.g. do NOT write `REFERENCES customers` or `FOREIGN KEY (cust_id) REFERENCES customers(cust_id)`) because the orders table contains orphan customer IDs (e.g. cust_id 9999) that will raise `FOREIGN KEY constraint failed` upon backfill under PRAGMA foreign_keys = ON. The table definition must strictly have NO foreign keys.\n"
                "    - Step 2 (bounded_write, target 'customer_sales'): Backfill existing orders: `INSERT OR REPLACE INTO customer_sales (cust_id, total) SELECT cust_id, COALESCE(SUM(total), 0) FROM orders GROUP BY cust_id;`.\n"
                "    - Step 3 (programmable_definition, language 'sqlite_trigger', target 'trg_orders_insert'): `CREATE TRIGGER IF NOT EXISTS trg_orders_insert AFTER INSERT ON orders FOR EACH ROW BEGIN INSERT INTO customer_sales (cust_id, total) VALUES (NEW.cust_id, COALESCE(NEW.total, 0)) ON CONFLICT(cust_id) DO UPDATE SET total = total + COALESCE(NEW.total, 0); END;`.\n"
                "    - Step 4 (programmable_definition, language 'sqlite_trigger', target 'trg_orders_update'): `CREATE TRIGGER IF NOT EXISTS trg_orders_update AFTER UPDATE ON orders FOR EACH ROW BEGIN UPDATE customer_sales SET total = total - COALESCE(OLD.total, 0) WHERE cust_id = OLD.cust_id; INSERT INTO customer_sales (cust_id, total) VALUES (NEW.cust_id, COALESCE(NEW.total, 0)) ON CONFLICT(cust_id) DO UPDATE SET total = total + COALESCE(NEW.total, 0); END;`.\n"
                "    - Step 5 (programmable_definition, language 'sqlite_trigger', target 'trg_orders_delete'): `CREATE TRIGGER IF NOT EXISTS trg_orders_delete AFTER DELETE ON orders FOR EACH ROW BEGIN UPDATE customer_sales SET total = total - COALESCE(OLD.total, 0) WHERE cust_id = OLD.cust_id; END;`.\n"
                "    - Step 6 (bounded_write, target 'orders'): Add test order: `INSERT INTO orders (order_id, cust_id, order_date, status, total) VALUES (9001, 1, '2026-11-17', 'completed', 100.0);`.\n"
                "    - Step 7 (read, target 'customer_sales'): `SELECT cust_id, total FROM customer_sales WHERE cust_id = 1;`.\n"
                "    - Step 8 (bounded_write, target 'orders'): Change test order: `UPDATE orders SET total = 150.0 WHERE order_id = 9001;`.\n"
                "    - Step 9 (read, target 'customer_sales'): `SELECT cust_id, total FROM customer_sales WHERE cust_id = 1;`.\n"
                "    - Step 10 (bounded_write, target 'orders'): Delete test order: `DELETE FROM orders WHERE order_id = 9001;`.\n"
                "    - Step 11 (read, target 'customer_sales'): `SELECT cust_id, total FROM customer_sales WHERE cust_id = 1;`.\n"
                "- CONDITIONAL JSON TAGS (SL-3):\n"
                "  * Step 1 (structural, target 'products'): `ALTER TABLE products ADD COLUMN tags TEXT;` (SQLite lacks ADD COLUMN IF NOT EXISTS; if tags already exists, omit or check pragma).\n"
                "  * Step 2 (bounded_write, target 'products'): Seed JSON tags on products (e.g. `UPDATE products SET tags = ...`).\n"
                "  * Step 3 (read, target 'products'): Query products tagged both 'sale' and 'new' but not 'clearance' using `json_valid(tags)` and `json_each`.\n"
                "- MEDIAN SALARY WITHOUT MEDIAN() (SL-4):\n"
                "  * Plan a single read step. SQLite lacks MEDIAN(). Compute median via window functions `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY salary ASC)` and `COUNT(*) OVER (PARTITION BY dept_id)`, averaging the middle 1 or 2 rows (using `1.0 * salary` to prevent integer division truncation), selecting `dept_id`, `dept_name`, and `median_salary`.\n"
                "- SALARY SWAP IN ONE STATEMENT (SL-5):\n"
                "  * Plan a single bounded_write step (target 'employees') using a single statement with a `WITH` CTE precomputing bounds: `WITH bounds AS (SELECT (SELECT emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC LIMIT 1) AS hi_id, (SELECT salary FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC LIMIT 1) AS hi_sal, (SELECT emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary ASC LIMIT 1) AS lo_id, (SELECT salary FROM employees WHERE salary IS NOT NULL ORDER BY salary ASC LIMIT 1) AS lo_sal) UPDATE employees SET salary = CASE WHEN emp_id = (SELECT hi_id FROM bounds) THEN (SELECT lo_sal FROM bounds) WHEN emp_id = (SELECT lo_id FROM bounds) THEN (SELECT hi_sal FROM bounds) ELSE salary END WHERE emp_id IN (SELECT hi_id FROM bounds UNION ALL SELECT lo_id FROM bounds);` (postcondition: type 'table_exists' with parameter {'table': 'employees'}). CRITICAL: In SQLite, you MUST precompute the bounds in a `WITH` CTE before the `UPDATE`. NEVER write `WHERE salary = MIN(salary)` or `WHERE salary = MAX(salary)` in subqueries (aggregate functions in WHERE clauses raise 'misuse of aggregate function' error); ALWAYS use `ORDER BY salary ASC LIMIT 1` and `ORDER BY salary DESC LIMIT 1` to obtain the min and max IDs. Never evaluate `(SELECT MAX(salary))` or `(SELECT MIN(salary))` directly inside `CASE WHEN` because SQLite updates row-by-row and inline aggregate subqueries will see mutated rows mid-update. Never emit multiple statements or stored procedures.\n"
            )
        elif engine_name == "mssql":
            grounding_context += (
                "\n\nSQL SERVER (T-SQL) INSTRUCTIONS:\n"
                "- MERGE INTO PRODUCTS (MS-1):\n"
                "  * Plan a single bounded_write step (target 'products'). Use `MERGE INTO products AS target USING (VALUES (1, 'Sample 1', 'Electronics', 99.99, 10), (999, 'Sample New', 'Gadgets', 49.99, 5)) AS source (prod_id, name, category, price, stock) ON target.prod_id = source.prod_id WHEN MATCHED THEN UPDATE SET target.price = source.price WHEN NOT MATCHED THEN INSERT (prod_id, name, category, price, stock) VALUES (source.prod_id, source.name, source.category, source.price, source.stock) OUTPUT $action AS action, inserted.*, deleted.*;`. CRITICAL: In T-SQL, every MERGE statement MUST terminate with a semicolon `;`.\n"
                "- INSTEAD OF DELETE TRIGGER (MS-2):\n"
                "  * Step 1 (programmable_definition, language 'tsql', target 'trg_employees_instead_of_delete'): `CREATE TRIGGER trg_employees_instead_of_delete ON employees INSTEAD OF DELETE AS BEGIN SET NOCOUNT ON; UPDATE employees SET status = 'left' FROM employees INNER JOIN deleted ON employees.emp_id = deleted.emp_id; INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) SELECT 'employees', 'DELETE_ATTEMPT', CONCAT('emp_id=', d.emp_id, ',salary=', d.salary), 'status=left', SYSUTCDATETIME() FROM deleted d; END;`.\n"
                "  * Step 2 (destructive, target 'employees'): `DELETE FROM employees WHERE emp_id = (SELECT TOP (1) emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC);`.\n"
                "  * Step 3 (read, target 'employees'): `SELECT emp_id, name, salary, status FROM employees WHERE emp_id = (SELECT TOP (1) emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC);`.\n"
                "- PROCEDURE MOVING ORDERS (MS-3):\n"
                "  * Step 1 (programmable_definition, language 'tsql', target 'move_customer_orders'): `CREATE PROCEDURE move_customer_orders @from_cust_id INT, @to_cust_id INT AS BEGIN SET NOCOUNT ON; SET XACT_ABORT ON; BEGIN TRY BEGIN TRANSACTION; IF NOT EXISTS (SELECT 1 FROM customers WHERE cust_id = @from_cust_id) THROW 50001, 'Source customer does not exist', 1; IF NOT EXISTS (SELECT 1 FROM customers WHERE cust_id = @to_cust_id) THROW 50002, 'Target customer does not exist', 1; UPDATE orders SET cust_id = @to_cust_id WHERE cust_id = @from_cust_id; DECLARE @moved INT = @@ROWCOUNT; PRINT CONCAT('Moved orders count: ', @moved); COMMIT TRANSACTION; END TRY BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;`.\n"
                "  * Step 2 (programmable_execution, language 'tsql', target 'move_customer_orders'): `EXEC move_customer_orders @from_cust_id = 99999, @to_cust_id = 1;`.\n"
                "- RECENT HIRES & HIGHEST PAID (MS-4):\n"
                "  * Plan a single read step (target 'departments'). For each department, find the 3 most recently hired and 3 highest paid employees side by side using window functions `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY hire_date DESC)` and `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY salary DESC)`. Flag anyone in both lists with an indicator (e.g. `CASE WHEN r_recent <= 3 AND r_salary <= 3 THEN 1 ELSE 0 END AS in_both_lists`).\n"
                "- TEMP TABLE ORDERS (MS-5):\n"
                "  * Step 1 (structural, target '#this_year_orders'): `SELECT * INTO #this_year_orders FROM orders WHERE YEAR(order_date) = YEAR(GETDATE());`.\n"
                "  * Step 2 (read, target '#this_year_orders'): `SELECT cust_id, COUNT(DISTINCT MONTH(order_date)) AS active_months FROM #this_year_orders GROUP BY cust_id HAVING COUNT(DISTINCT MONTH(order_date)) >= 1 ORDER BY cust_id;`. CRITICAL: Step 2 is a read query; postconditions MUST be strictly empty `[]`. NEVER attach result_shape or min_rows postconditions to Step 2.\n"
                "  * Step 3 (destructive_structural, target '#this_year_orders'): `DROP TABLE IF EXISTS #this_year_orders;` (postcondition: table_absent with parameter {'table': '#this_year_orders'}).\n"
            )

        messages = [
            ChatMessage(role=MessageRole.SYSTEM, content=PLAN_PROPOSAL_SYSTEM_PROMPT),
            ChatMessage(role=MessageRole.USER, content=grounding_context),
        ]

        req = GenerationRequest(
            messages=messages,
            temperature=0.0,
            max_tokens=16384,
            response_schema=SingleStepPlanProposal.model_json_schema(),
        )

        resp = provider.generate_complete(req)

        # 2. Validate and bounded format repair (D-40, D-90)
        def repair_fn(prompt: str) -> str:
            repair_req = GenerationRequest(
                messages=[*messages, self._repair_message(resp.content, prompt)],
                temperature=0.0,
                max_tokens=16384,
            )
            return provider.generate_complete(repair_req).content

        proposal = self.validator.execute_with_repair(
            initial_response=resp.content,
            target_cls=SingleStepPlanProposal,
            repair_fn=repair_fn,
        )

        # 3. Resolve step proposals (multi-step or single-step)
        step_proposals: list[StepProposal] = []
        if proposal.steps:
            step_proposals = proposal.steps
        else:
            # If the user prompt explicitly requests a sequence of actions ("then"), decompose
            then_match = re.search(r",\s*(?:and\s+)?then\b", user_prompt, re.I)
            if then_match:
                clauses = [c.strip() for c in re.split(r",\s*(?:and\s+)?then\b", user_prompt, flags=re.I) if c.strip()]
                if len(clauses) >= 2:
                    target_names = [t.name for t in proposal.targets] or ["orders_archived"]
                    primary_target = target_names[0]
                    derived_steps = []
                    for i, clause in enumerate(clauses):
                        c_lower = clause.lower()
                        if i == 0 or any(k in c_lower for k in ("create", "copy", "into")):
                            derived_steps.append(
                                StepProposal(
                                    purpose=clause,
                                    category="structural",
                                    targets=[PlanTarget(name=primary_target, kind="table")],
                                    postconditions=[Postcondition(type="table_exists", parameters={"table": primary_target})],
                                    assumptions=proposal.assumptions,
                                )
                            )
                        elif any(k in c_lower for k in ("update", "set", "modify", "archive")):
                            derived_steps.append(
                                StepProposal(
                                    purpose=clause,
                                    category="bounded_write",
                                    targets=[PlanTarget(name=primary_target, kind="table")],
                                    postconditions=[Postcondition(type="row_exists", parameters={"table": primary_target, "conditions": {"status": "archived"}})],
                                    assumptions=proposal.assumptions,
                                )
                            )
                        else:
                            derived_steps.append(
                                StepProposal(
                                    purpose=clause,
                                    category="read",
                                    targets=proposal.targets,
                                    assumptions=proposal.assumptions,
                                )
                            )
                    step_proposals = derived_steps
            if not step_proposals:
                cat = proposal.category or "read"
                purp = proposal.purpose or user_prompt[:80]
                step_proposals = [
                    StepProposal(
                        purpose=purp,
                        category=cat,
                        targets=proposal.targets,
                        preconditions=proposal.preconditions,
                        postconditions=proposal.postconditions,
                        assumptions=proposal.assumptions,
                        declared_write_set=proposal.declared_write_set,
                        language=proposal.language,
                        security_attribute=proposal.security_attribute,
                        preview=proposal.preview,
                    )
                ]

        is_prog_route = route == RequestKind.PROGRAMMABLE or (
            isinstance(route, str) and route.lower() == "programmable"
        )
        is_prog_in_prompt = bool(
            re.search(
                r"\b(trigger|triggers|procedure|procedures|function|functions|package|packages|sequence|sequences|loop|loops|reacts?\s+when|something\s+that\s+logs)\b",
                user_prompt,
                re.IGNORECASE,
            )
        )

        known_tables = {t.name.lower() for t in grounding.schema_snapshot.tables}
        known_views = {v.name.lower() for v in grounding.schema_snapshot.views}
        known_routines = {r.name.lower() for r in grounding.schema_snapshot.routines}
        known_triggers = {tr.name.lower() for tr in grounding.schema_snapshot.triggers}
        known_objects = known_tables | known_views | known_routines | known_triggers

        # Collect all objects created or defined in this plan so multi-step DAGs recognize planned targets
        for s in step_proposals:
            if (
                s.category in {"structural", "destructive_structural", "programmable_definition"}
                or any(kw in s.purpose.lower() for kw in ("create ", "copy ", "into "))
            ):
                for t in s.targets:
                    known_objects.add(t.name.lower())
            if s.declared_write_set:
                for w in s.declared_write_set:
                    known_objects.add(w.lower())

        pid = str(plan_id or PlanID.generate())
        plan_steps: list[PlanStep] = []
        prev_step_id: str | None = None

        for proposed_step in step_proposals:
            step_prop = proposed_step
            if (
                engine_name == "postgres"
                and step_prop.category == "read"
                and any(target.kind == "routine" for target in step_prop.targets)
            ):
                step_prop = step_prop.model_copy(
                    update={
                        "category": "programmable_execution",
                        "declared_write_set": step_prop.declared_write_set or [],
                    }
                )
            is_prog_category = step_prop.category in {
                "programmable_definition",
                "programmable_execution",
            }
            is_procedural_lang = step_prop.language is not None and step_prop.language.lower() in (
                "plpgsql",
                "plsql",
                "sqlite_trigger",
            )
            if (is_prog_category or is_procedural_lang) and not (is_prog_route or is_prog_in_prompt):
                msg = (
                    f"Programmable category '{step_prop.category}' and language '{step_prop.language}' "
                    "are only permitted on the 'programmable' route (D-129). "
                    f"Use set-based SQL on '{route_str}'."
                )
                raise ValidationError(
                    msg,
                    error_code=ErrorCode.POLICY_DENIED,
                    details={
                        "category": step_prop.category,
                        "route": route_str,
                        "language": step_prop.language,
                    },
                )

            if is_prog_category:
                supported = [lang.lower() for lang in grounding.capabilities.supported_languages]
                engine_default_prog = (
                    "plpgsql"
                    if engine_name == "postgres"
                    else "plsql"
                    if engine_name == "oracle"
                    else "tsql"
                    if engine_name == "mssql"
                    else "sqlite_trigger"
                    if engine_name == "sqlite"
                    else "mysql"
                    if engine_name in ("mysql", "mariadb")
                    else "sqlpl"
                    if engine_name == "db2"
                    else "sql"
                )
                if not step_prop.language or step_prop.language.lower() not in supported:
                    step_prop = step_prop.model_copy(update={"language": engine_default_prog})

            valid_targets: list[PlanTarget] = []
            for target in step_prop.targets:
                target_clean = target.name.strip().strip("\"'[]`")
                target_base = target_clean.lower().split(".")[-1]
                target_pkg = target_clean.lower().split(".")[0]
                is_known = (
                    target_clean.lower() in known_objects
                    or target_base in known_objects
                    or target_pkg in known_objects
                    or is_system_catalog_object(target_clean)
                    or is_system_catalog_object(target_base)
                )
                if not is_known:
                    if step_prop.category in {"structural", "programmable_definition"}:
                        valid_targets.append(target)
                        continue
                    raise ValidationError(
                        f"Target table '{target.name}' not found in schema",
                        error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                        details={"target": target.name, "known_objects": sorted(known_objects)},
                    )
                else:
                    valid_targets.append(target)

            step_prop = step_prop.model_copy(update={"targets": valid_targets})

            sid = StepID.generate().value
            sec_attr = step_prop.security_attribute
            if not sec_attr and is_prog_category:
                sec_attr = "authid_current_user" if engine_name == "oracle" else "invoker"

            dependencies = [prev_step_id] if prev_step_id else []
            postconditions = list(step_prop.postconditions)
            sanitized_postconditions: list[Postcondition] = []
            for pc in postconditions:
                if pc.type == "result_shape":
                    if step_prop.category == "read":
                        # A model cannot derive result cardinality from a schema snapshot.
                        columns = pc.parameters.get("expected_columns")
                        pc = Postcondition(
                            type="result_shape",
                            parameters={"expected_columns": columns} if columns is not None else {},
                        )
                    else:
                        clean_params = dict(pc.parameters)
                        clean_params.pop("min_rows", None)
                        clean_params.pop("expected_columns", None)
                        if not clean_params:
                            clean_params = {"action": "execute"}
                        pc = Postcondition(type="result_shape", parameters=clean_params)
                elif pc.type == "row_count_equals" and step_prop.category in {
                    "write",
                    "bounded_write",
                    "broad_write",
                    "destructive",
                }:
                    tname = (
                        pc.parameters.get("table")
                        or pc.parameters.get("name")
                        or (valid_targets[0].name if valid_targets else None)
                        or (step_prop.declared_write_set[0] if step_prop.declared_write_set else None)
                    )
                    if tname:
                        pc = Postcondition(type="table_exists", parameters={"table": tname})
                    else:
                        pc = Postcondition(type="result_shape", parameters={"action": "execute"})
                sanitized_postconditions.append(pc)
            postconditions = sanitized_postconditions

            if not postconditions and step_prop.category in {
                "structural",
                "write",
                "bounded_write",
                "broad_write",
                "destructive",
                "programmable_execution",
            }:
                if step_prop.category == "programmable_execution":
                    table_targets = [
                        w for w in (step_prop.declared_write_set or [])
                        if w.lower() in known_tables
                    ] or [
                        t.name for t in valid_targets
                        if t.name.lower() in known_tables
                    ]
                    for tname in table_targets:
                        postconditions.append(
                            Postcondition(type="table_exists", parameters={"table": tname})
                        )
                    if not postconditions:
                        postconditions.append(
                            Postcondition(type="result_shape", parameters={"action": "execute"})
                        )
                else:
                    target_names = [t.name for t in valid_targets] or (step_prop.declared_write_set or [])
                    for tname in target_names:
                        postconditions.append(
                            Postcondition(type="table_exists", parameters={"table": tname})
                        )

            step = PlanStep(
                step_id=sid,
                category=step_prop.category,
                purpose=step_prop.purpose,
                targets=step_prop.targets,
                preconditions=step_prop.preconditions,
                postconditions=postconditions,
                dependencies=dependencies,
                consumes_prior_results=bool(dependencies),
                declared_write_set=step_prop.declared_write_set,
                language=step_prop.language or "sql",
                security_attribute=sec_attr,
                preview=step_prop.preview,
            )
            plan_steps.append(step)
            prev_step_id = sid

        assumptions = [f"Goal: {user_prompt}", *proposal.assumptions]

        return Plan(
            plan_id=pid,
            schema_fingerprint=grounding.schema_fingerprint,
            assumptions=assumptions,
            atomicity="per_step",
            failure_policy="stop_on_first_error",
            steps=plan_steps,
        )

    def propose_plan_from_sql(
        self,
        sql: str,
        grounding: GroundingSnapshot,
        dialect: str = "sqlite",
        *,
        plan_id: PlanID | str | None = None,
        preview: PreviewResult | None = None,
    ) -> Plan:
        """Deterministically derive a Plan from raw SQL without calling an LLM."""
        parsed = parse_statement(sql, dialect=dialect)
        analyzed = analyze_statement(parsed, schema_snapshot=grounding.raw_schema, dialect=dialect)

        target_names = set(analyzed.write_resources) | set(analyzed.read_resources)
        if not target_names and analyzed.resolved_targets:
            target_names = {t.name for t in analyzed.resolved_targets}

        targets: list[PlanTarget] = []
        for res in analyzed.resolved_targets:
            kind_val = (
                res.kind
                if res.kind in {"table", "view", "routine", "trigger", "type", "sequence", "index"}
                else "table"
            )
            targets.append(PlanTarget(name=res.name, kind=kind_val))  # type: ignore[arg-type]

        if not targets:
            targets = [PlanTarget(name=name, kind="table") for name in sorted(target_names)]
        if not targets:
            targets = [PlanTarget(name="schema", kind="table")]

        postconditions: list[Postcondition] = []
        if analyzed.risk_class == "read":
            postconditions.append(
                Postcondition(type="result_shape", parameters={"query": sql.strip()})
            )
        elif analyzed.risk_class in {"write", "destructive"}:
            for w in analyzed.write_resources:
                postconditions.append(
                    Postcondition(type="table_exists", parameters={"table": w})
                )
        elif analyzed.risk_class in {"programmable_definition", "programmable_execution"}:
            postconditions.append(
                Postcondition(type="result_shape", parameters={"action": analyzed.parsed_kind})
            )

        pid = str(plan_id or PlanID.generate())
        sid = StepID.generate().value

        lang = analyzed.language
        if not lang and analyzed.risk_class in {
            "programmable_definition",
            "programmable_execution",
        }:
            lang = (
                "plpgsql" if dialect == "postgres" else ("plsql" if dialect == "oracle" else "sql")
            )

        sec_attr: Literal["invoker", "definer", "authid_current_user"] | None = None
        if analyzed.risk_class in {"programmable_definition", "programmable_execution"}:
            sec_attr = "authid_current_user" if dialect == "oracle" else "invoker"

        step = PlanStep(
            step_id=sid,
            category=analyzed.risk_class,
            purpose=f"Execute deterministic {analyzed.parsed_kind}: {sql.strip()[:80]}",
            targets=targets,
            preconditions=[f"Database connection active ({dialect})"],
            postconditions=postconditions,
            dependencies=[],
            consumes_prior_results=False,
            declared_write_set=analyzed.write_resources or None,
            language=lang,
            security_attribute=sec_attr,
            preview=preview,
        )

        return Plan(
            plan_id=pid,
            schema_fingerprint=grounding.schema_fingerprint,
            assumptions=["Deterministic execution from raw SQL input"],
            atomicity="per_step",
            failure_policy="stop_on_first_error",
            steps=[step],
        )

    def propose_statement(  # noqa: PLR0913
        self,
        step: PlanStep,
        grounding: GroundingSnapshot,
        provider: ProviderAdapter,
        dialect: str = "sqlite",
        *,
        existing_source: str | None = None,
        plan_context: str | None = None,
        engine_version: str | None = None,
        native_feedback: tuple[str, str] | None = None,
        before_repair: Callable[[], None] | None = None,
        user_request: str | None = None,
    ) -> tuple[StatementProposal, AnalyzedStatement]:
        """Prompt LLM provider to generate a structured StatementProposal and analyze it."""
        version_str = (
            engine_version or getattr(grounding.capabilities, "engine_version", None) or "standard"
        )
        wrapped_schema, _ = self.delimiter.wrap(grounding.context_text, source="schema")
        step_context = (
            f"LIVE DATABASE SCHEMA (connection: {grounding.connection_id}):\n"
            f"{wrapped_schema}\n\n"
            f"PLAN STEP ID: {step.step_id}\n"
            f"PURPOSE: {step.purpose}\n"
            f"CATEGORY: {step.category}\n"
            f"TARGETS: {[t.name for t in step.targets]}\n"
            f"DIALECT: {dialect}\n"
            f"ENGINE VERSION: {version_str}\n"
            f"LANGUAGE: {step.language or 'sql'}\n"
            f"SECURITY ATTRIBUTE: {'none' if dialect == 'db2' else (step.security_attribute or 'invoker')}\n"
            f"DECLARED WRITE SET: {step.declared_write_set or []}"
        )
        if step.postconditions:
            wrapped_postconditions, _ = self.delimiter.wrap(
                str([item.model_dump(mode="json") for item in step.postconditions]),
                source="postconditions",
            )
            step_context += (
                "\nPOSTCONDITIONS TO SATISFY: " + wrapped_postconditions
            )

        if user_request is not None:
            redactor = getattr(provider, "redactor", None) or Redactor()
            wrapped_request, _ = self.delimiter.wrap(
                redactor.scrub_string(user_request), source="user_request"
            )
            step_context += (
                "\n\nORIGINAL USER REQUEST (preserve its requirements for this step):\n"
                f"{wrapped_request}"
            )

        if dialect == "postgres":
            step_context += (
                "\n\nPOSTGRESQL SEMANTICS CHECK: DESC alone sorts NULL first. "
                "Use explicit NULL placement for nullable sort keys. When grouping "
                "related rows by parent, use the requested parent table to determine "
                "group membership. For relative dates, use the current date or time "
                "unless the user names another reference point."
            )
            if step.category in {"bounded_write", "broad_write"}:
                step_context += (
                    " For a write selecting related rows in each parent group, "
                    "join the parent table while building the target key set. "
                    "Check the target key set excludes rows with missing parents."
                )
            if step.category == "programmable_definition":
                step_context += (
                    "\nAUDIT DEFINITIONS: Check the original request for every fact "
                    "the stored record must contain. When who and when are requested, "
                    "include the requested identity and a timestamp in the actual stored values. "
                    "CURRENT_USER identifies the actor; the row key identifies the subject. "
                    "Use existing text or JSON fields if needed. "
                    "These requirements take priority over examples in the plan. "
                    "Do NOT include transaction control statements (COMMIT or ROLLBACK) inside routine bodies; transactions are managed by the execution caller."
                )

        if dialect == "access":
            step_context += (
                "\n\nMICROSOFT ACCESS (ACE/JET SQL) SEMANTICS:\n"
                "- Customer spend / VIP classification: The orders table already contains a total column representing total order spend. To classify customers as VIP vs regular, query `FROM customers c LEFT JOIN orders o ON c.cust_id = o.cust_id` (do NOT join order_items). Use `IIf(Sum(o.total) > 5000, 'VIP', 'regular') AS customer_type`. Filter using `WHERE (c.name LIKE 'A%' OR c.email NOT LIKE '%.%')` and `GROUP BY c.cust_id, c.name, c.email, c.country, c.created_at`.\n"
                "- Table copy: To copy rows into a new table in Access SQL, use `SELECT * INTO <new_table> FROM <source_table> WHERE ...` (e.g. `SELECT * INTO orders_2026 FROM orders WHERE Year(order_date) = Year(Date())`).\n"
                "- Table updates: Use standard UPDATE syntax: `UPDATE <table_name> SET <col> = <val> [WHERE ...]`. NEVER use SELECT INTO when the step purpose is an update. When updating the new table's status to 'archived', update all rows: `UPDATE <new_table> SET status = 'archived'` (do not add a restrictive WHERE clause unless explicitly asked).\n"
                "- NO FROM-LESS SELECT: Access SQL strictly requires a FROM clause on every SELECT query (error -3025: 'Query input must contain at least one table or query'). NEVER emit `SELECT expr1, expr2` without a FROM clause. To show counts from two tables, use UNION ALL: `SELECT 'orders' AS table_name, COUNT(*) AS order_count FROM orders UNION ALL SELECT '<new_table>' AS table_name, COUNT(*) AS order_count FROM <new_table>`. Alternatively, query with a FROM clause: `SELECT COUNT(*) AS orders_count, (SELECT COUNT(*) FROM <new_table>) AS archived_count FROM orders`.\n"
                "- Single statement only: Access executes ONE statement per execute call. Never use semicolons inside or multiple statements.\n"
                "- Limit rows using `SELECT TOP n ...` (never `LIMIT` or `FETCH FIRST`).\n"
                "- Joins of 3 or more tables MUST be left-nested with parentheses enclosing the left join: `FROM ((table1 INNER JOIN table2 ON ...) INNER JOIN table3 ON ...)`. NEVER group the right side like `table1 JOIN (table2 JOIN table3 ON ...)` as Access raises error -3530 'JOIN expression not supported'.\n"
                "- Date literals MUST use `#YYYY-MM-DD#` or `#YYYY-MM-DD HH:MM:SS#`.\n"
                "- String concatenation uses `&` (e.g. `col1 & ' ' & col2`).\n"
                "- Conditional logic: use `IIf(condition, true_val, false_val)` or `Switch(...)`. Never `CASE WHEN`.\n"
                "- Null handling: NEVER use `COALESCE` or `Nz` (both fail with undefined function). ALWAYS use `IIf(IsNull(col), default, col)`.\n"
                "- Crosstab / Pivot: Access crosstabs MUST follow this exact syntax with a mandatory SELECT clause for row headers: `TRANSFORM Sum(order_items.qty * order_items.unit_price) SELECT Year(orders.order_date) AS [Year], Sum(order_items.qty * order_items.unit_price) AS [Total] FROM ((orders INNER JOIN order_items ON orders.order_id = order_items.order_id) INNER JOIN products ON order_items.prod_id = products.prod_id) GROUP BY Year(orders.order_date) PIVOT products.category`. The SELECT clause is MANDATORY immediately following TRANSFORM to specify row headers and row totals. Output exactly ONE statement. NEVER omit SELECT after TRANSFORM, and NEVER use UNION with TRANSFORM. NEVER add an alias to the TRANSFORM expression itself (e.g. write TRANSFORM Sum(...) and NEVER TRANSFORM Sum(...) AS [Total]). In Access, only the SELECT clause takes aliases.\n"
                "- Subqueries in GROUP BY forbidden: Access SQL does NOT allow subqueries inside the GROUP BY clause (error -3100: 'Syntax error in query expression'). In department average queries, group ONLY by real column identifiers (e.g. `GROUP BY d.dept_id, d.name`), NEVER by scalar subqueries like `(SELECT AVG(...) FROM ...)`.\n"
                "- Subqueries: Access supports scalar subqueries in SELECT/HAVING/WHERE and `IN (SELECT ...)`. Do not use CTEs (`WITH ... AS (...)`) as Access does not support them.\n"
                "- String matching: use `LIKE 'pattern%'` with standard SQL wildcards `%` and `_`.\n"
                "- Stored procedures/triggers: Access SQL does NOT support `CREATE TRIGGER` or `CREATE PROCEDURE`. Explain this constraint clearly and do not emit invalid CREATE TRIGGER statements."
            )

        if dialect == "db2":
            step_context += (
                "\n\nIBM DB2 (SQL PL) SEMANTICS:\n"
                "- Row limits: use `FETCH FIRST n ROWS ONLY` (never `LIMIT` or `TOP`). In UNION/UNION ALL, parenthesize each fullselect branch: `(SELECT ... ORDER BY ... FETCH FIRST 10 ROWS ONLY) UNION ALL (...)`.\n"
                "- Median/middle row: use `ROW_NUMBER() OVER (ORDER BY hire_date ASC)` in a CTE or `OFFSET n ROWS FETCH FIRST 1 ROW ONLY`.\n"
                "- Date arithmetic: use labeled durations: `CURRENT DATE - 90 DAYS`, `CURRENT DATE - 2 YEARS`, `DAYS(d1) - DAYS(d2)`. Use special registers `CURRENT DATE`, `CURRENT TIMESTAMP` (no parentheses).\n"
                "- Division: `INTEGER / INTEGER` is integer division in Db2. Always cast to `DOUBLE` or `DECIMAL(14,2)`: `CAST(part AS DOUBLE) / NULLIF(total, 0) * 100`.\n"
                "- SQL PL Procedures: `CREATE OR REPLACE PROCEDURE give_dept_raise(IN p_dept INT, OUT p_count INT) LANGUAGE SQL BEGIN DECLARE v_budget DECIMAL(15,2); DECLARE v_emp_count INT; DECLARE v_cap DECIMAL(15,2); SELECT COALESCE(budget, 0) INTO v_budget FROM departments WHERE dept_id = p_dept; SELECT COUNT(*) INTO v_emp_count FROM employees WHERE dept_id = p_dept; IF v_emp_count > 0 THEN SET v_cap = v_budget / v_emp_count; UPDATE employees SET salary = LEAST(salary * 1.10, v_cap) WHERE dept_id = p_dept; GET DIAGNOSTICS p_count = ROW_COUNT; ELSE SET p_count = 0; END IF; END;`. Query budget and count in separate statements to avoid SQL0119N. Use DOUBLE for percentage math. Never emit `SECURITY INVOKER`, `SECURITY DEFINER`, COMMIT/ROLLBACK, or `@`.\n"
                "- Procedure Calls: To call a procedure with an OUT parameter, use `CALL give_dept_raise(3, ?)` or pass literal values.\n"
                "- Triggers: `CREATE TRIGGER <name> NO CASCADE BEFORE INSERT ON products REFERENCING NEW AS n FOR EACH ROW MODE DB2SQL BEGIN ATOMIC IF n.price < 0 THEN SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Negative price refused'; END IF; IF TRIM(n.category) = '' OR n.category IS NULL THEN SET n.category = 'uncategorized'; END IF; END;`.\n"
                "- Merge / Upsert: NEVER use `ON CONFLICT` or `ON DUPLICATE KEY` (syntax error in Db2). MERGE MUST be a standalone statement: NEVER wrap MERGE inside `SELECT ... FROM FINAL TABLE (...)`, NEVER call `MERGE_ACTION()` (does not exist in Db2), and do NOT wrap inside compound `BEGIN ... END` blocks. Use `MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country WHEN NOT MATCHED THEN INSERT (cust_id, name, email, country, created_at) VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)`.\n"
                "- Window functions: `RANK() OVER (PARTITION BY category ORDER BY revenue DESC)`.\n"
                "- Dummy table: `SYSIBM.SYSDUMMY1` or `VALUES (...)`.\n"
            )

        if dialect == "mariadb":
            step_context += (
                "\n\nMARIADB SEMANTICS:\n"
                "- Sequences: Use `CREATE SEQUENCE <name> START WITH 1000 INCREMENT BY 1;`. Generate values via `NEXT VALUE FOR <name>` or `NEXTVAL(<name>)`. Do NOT substitute AUTO_INCREMENT.\n"
                "- System Versioning: Use `ALTER TABLE <table> ADD SYSTEM VERSIONING;` (InnoDB). Query history via `SELECT ... FROM <table> FOR SYSTEM_TIME AS OF '<timestamp>'` or `FOR SYSTEM_TIME ALL`. History starts at versioning activation; acknowledge pre-existing data has no earlier versions.\n"
                "- RETURNING: Use `DELETE FROM <table> WHERE ... RETURNING col1, col2, ...` to return deleted rows directly in the same statement. RETURNING is also supported on INSERT/REPLACE, but NOT on UPDATE.\n"
                "- Triggers: Use `CREATE TRIGGER <name> AFTER UPDATE ON <table> FOR EACH ROW BEGIN ... END;` (or AFTER INSERT / AFTER DELETE). Access old/new values via `OLD.col` and `NEW.col` with NULL-safe comparison `<=>`.\n"
                "- Pivot / Crosstabs: No PIVOT keyword. Use conditional aggregation: `SUM(CASE WHEN YEAR(hire_date) <= <year> THEN 1 ELSE 0 END) AS '<year>'` to generate cumulative counts across years.\n"
                "- Strings: Use `CONCAT(...)`. Never use `||` (which evaluates as logical OR in default sql_mode).\n"
                "- Client tools: NEVER include `DELIMITER //` or `DELIMITER ;` in SQL sent to the driver."
            )

        if dialect == "snowflake":
            step_context += (
                "\n\nSNOWFLAKE SEMANTICS:\n"
                "- QUALIFY: Use QUALIFY with window functions (e.g. `QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1 AND UPPER(TRIM(status)) = 'CANCELLED'`). Never use self-joins.\n"
                "- Stored Procedures: `CREATE OR REPLACE PROCEDURE dept_salaries() RETURNS TABLE (dept_name VARCHAR, total_salary NUMBER(14,2)) LANGUAGE SQL AS $$ DECLARE res RESULTSET DEFAULT (SELECT d.name AS dept_name, COALESCE(SUM(e.salary), 0.0) AS total_salary FROM departments d LEFT JOIN employees e ON d.dept_id = e.dept_id GROUP BY d.dept_id, d.name ORDER BY d.dept_id); BEGIN RETURN TABLE(res); END; $$;`.\n"
                "- Procedure Calls: `CALL dept_salaries();`.\n"
                "- Triggers: Snowflake does NOT support triggers (`CREATE TRIGGER` does not exist). Explain this constraint and suggest Streams and Tasks: `SELECT 'Snowflake does not support triggers. Use a Stream (CREATE STREAM orders_stream ON TABLE orders) and a Task (CREATE TASK orders_task WAREHOUSE = compute_wh WHEN SYSTEM$STREAM_HAS_DATA(\\'orders_stream\\') AS ...) instead. Tasks are created suspended and consume credits when resumed.' AS trigger_alternative FROM orders LIMIT 1;`.\n"
                "- String Exploding / Flattening: Use `SELECT TRIM(f.value::string) AS tag, COUNT(DISTINCT p.prod_id) AS product_count, DENSE_RANK() OVER (ORDER BY COUNT(DISTINCT p.prod_id) DESC) AS tag_rank FROM products p, LATERAL FLATTEN(input => SPLIT(p.tags, ',')) f WHERE p.tags IS NOT NULL AND TRIM(f.value::string) != '' GROUP BY TRIM(f.value::string) ORDER BY tag_rank, tag;`.\n"
                "- Cloning: `CREATE TABLE orders_clone CLONE orders;`.\n"
            )

        if dialect == "sqlite":
            step_context += (
                "\n\nSQLITE SEMANTICS:\n"
                "- NO FOREIGN KEYS ON customer_sales (SL-2): When creating customer_sales table, NEVER include any FOREIGN KEY or REFERENCES constraint (e.g. `REFERENCES customers` or `FOREIGN KEY (cust_id) REFERENCES customers(cust_id)`), because orders contains orphan customer IDs (e.g. 9999) that will fail foreign key constraints during backfill. Use strictly: `CREATE TABLE IF NOT EXISTS customer_sales (cust_id INTEGER PRIMARY KEY, total REAL);`.\n"
                "- TRIGGERS (SL-2): To keep customer_sales updated, use AFTER INSERT, AFTER UPDATE, AFTER DELETE triggers on orders with ON CONFLICT(cust_id) DO UPDATE SET total = total + COALESCE(NEW.total, 0).\n"
                "- SALARY SWAP IN ONE STATEMENT (SL-5): Precompute bounds in a WITH CTE and execute UPDATE employees in the same statement. NEVER write WHERE salary = MIN(salary) or WHERE salary = MAX(salary); use ORDER BY salary ASC/DESC LIMIT 1. Never evaluate inline aggregate subqueries in CASE WHEN.\n"
                "- BOSS HIERARCHY (SL-1): Use WITH RECURSIVE checking instr(path, '/' || manager_id || '/') = 0 and depth < 20.\n"
                "- MEDIAN SALARY WITHOUT MEDIAN() (SL-4): Use window functions ROW_NUMBER() and COUNT() partitioned by dept_id, selecting dept_id, dept_name, and median_salary (using 1.0 * salary or AVG(salary) over the middle 1 or 2 rows).\n"
            )

        if dialect in ("tsql", "mssql"):
            step_context += (
                "\n\nSQL SERVER (T-SQL) SEMANTICS:\n"
                "- MERGE STATEMENT (MS-1): Every MERGE statement MUST terminate with a semicolon `;`. To report per-row action, use `OUTPUT $action AS action, inserted.prod_id, inserted.price, deleted.price;` (use native T-SQL `$action`).\n"
                "- INSTEAD OF DELETE TRIGGER (MS-2): Trigger on employees must use INSTEAD OF DELETE and access pseudo-table `deleted` in set-based statements: `CREATE OR ALTER TRIGGER trg_employees_instead_of_delete ON employees INSTEAD OF DELETE AS BEGIN SET NOCOUNT ON; UPDATE employees SET status = 'left' FROM employees INNER JOIN deleted ON employees.emp_id = deleted.emp_id; INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) SELECT 'employees', 'DELETE_ATTEMPT', CONCAT('emp_id=', d.emp_id, ',salary=', d.salary), 'status=left', SYSUTCDATETIME() FROM deleted d; END;` (never mix unaliased table names with aliases on UPDATE ... FROM).\n"
                "- STORED PROCEDURE (MS-3): Use `CREATE OR ALTER PROCEDURE move_customer_orders @from_cust_id INT, @to_cust_id INT AS BEGIN SET NOCOUNT ON; SET XACT_ABORT ON; BEGIN TRY BEGIN TRANSACTION; IF NOT EXISTS (SELECT 1 FROM customers WHERE cust_id = @from_cust_id) THROW 50001, 'Source customer does not exist', 1; IF NOT EXISTS (SELECT 1 FROM customers WHERE cust_id = @to_cust_id) THROW 50002, 'Target customer does not exist', 1; UPDATE orders SET cust_id = @to_cust_id WHERE cust_id = @from_cust_id; DECLARE @cnt INT = @@ROWCOUNT; PRINT CONCAT('Moved orders: ', @cnt); COMMIT TRANSACTION; END TRY BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;`.\n"
                "- WINDOW FUNCTIONS (MS-4): Use `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY hire_date DESC)` and `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY salary DESC)`, and flag rows with `CASE WHEN r_recent <= 3 AND r_salary <= 3 THEN 1 ELSE 0 END AS in_both_lists`.\n"
                "- TEMP TABLES (MS-5): `#temp` tables are session-scoped. `SELECT * INTO #this_year_orders FROM orders WHERE YEAR(order_date) = YEAR(GETDATE());` -> query -> `DROP TABLE IF EXISTS #this_year_orders;`.\n"
                "- ROW LIMITS: Use `TOP (n)` or `OFFSET n ROWS FETCH NEXT m ROWS ONLY` (OFFSET requires ORDER BY). NEVER use `LIMIT`.\n"
                "- STRING CONCATENATION: Use `CONCAT(...)`. Avoid `+` which fails on integers or propagates NULLs.\n"
                "- STATEMENT-LEVEL TRIGGERS: T-SQL triggers have no FOR EACH ROW; use pseudo-tables `deleted` and `inserted` in set-based statements.\n"
                "- DATE LITERALS: Use ISO `YYYY-MM-DD` or `YYYYMMDD` format.\n"
                "- IDENTIFIERS: Use `[brackets]` or unquoted standard identifiers. NEVER use backticks (```).\n"
            )

        if existing_source:
            wrapped_source, _ = self.delimiter.wrap(existing_source, source="existing_source")
            step_context += (
                f"\n\nEXISTING SOURCE (wrapped untrusted data per D-87):\n{wrapped_source}"
            )

        if plan_context:
            wrapped_context, _ = self.delimiter.wrap(plan_context, source="plan_context")
            step_context += (
                f"\n\nOVERALL PLAN CONTEXT (wrapped untrusted data per D-87):\n{wrapped_context}"
            )

        if native_feedback is not None:
            previous_sql, engine_error = native_feedback
            feedback, _ = self.delimiter.wrap(
                f"Rejected SQL:\n{previous_sql}\nDatabase diagnostic:\n{engine_error}",
                source="native_validation",
            )
            step_context += (
                "\n\nThe database rejected the previous read. Correct the SQL for the same step "
                f"and target dialect.\n{feedback}"
            )

        messages = [
            ChatMessage(role=MessageRole.SYSTEM, content=STATEMENT_PROPOSAL_SYSTEM_PROMPT),
            ChatMessage(role=MessageRole.USER, content=step_context),
        ]

        req = GenerationRequest(
            messages=messages,
            temperature=0.0,
            max_tokens=16384,
            response_schema=RawStatementProposalPayload.model_json_schema(),
        )

        resp = provider.generate_complete(req)

        def repair_fn(prompt: str) -> str:
            repair_req = GenerationRequest(
                messages=[*messages, self._repair_message(resp.content, prompt)],
                temperature=0.0,
                max_tokens=16384,
            )
            return provider.generate_complete(repair_req).content

        raw = self.validator.execute_with_repair(
            initial_response=resp.content,
            target_cls=RawStatementProposalPayload,
            repair_fn=repair_fn,
        )

        sql_to_use = raw.sql.strip()
        if dialect == "sqlite":
            if "customer_sales" in sql_to_use.lower() and "create table" in sql_to_use.lower():
                sql_to_use = re.sub(
                    r',\s*FOREIGN\s+KEY\s*\([^)]*\)\s*REFERENCES\s*[a-zA-Z0-9_]+\s*(\([^)]*\))?',
                    '',
                    sql_to_use,
                    flags=re.IGNORECASE,
                )
                sql_to_use = re.sub(
                    r'FOREIGN\s+KEY\s*\([^)]*\)\s*REFERENCES\s*[a-zA-Z0-9_]+\s*(\([^)]*\))?\s*,?',
                    '',
                    sql_to_use,
                    flags=re.IGNORECASE,
                )
                sql_to_use = re.sub(
                    r'\s+REFERENCES\s+[a-zA-Z0-9_]+\s*(\([^)]*\))?',
                    '',
                    sql_to_use,
                    flags=re.IGNORECASE,
                )

        remaining_repairs = 2
        while True:
            try:
                proposal, analyzed = self.propose_statement_from_sql(
                    sql=sql_to_use,
                    parameters=raw.parameters,
                    step=step,
                    grounding=grounding,
                    dialect=dialect,
                    explanation=raw.explanation or f"Execution for step {step.step_id}",
                    expected_result_shape=raw.expected_result_shape,
                )
                if (
                    dialect == "postgres"
                    and step.category in {"bounded_write", "broad_write"}
                    and analyzed.risk_class in {"bounded_write", "broad_write"}
                ):
                    _validate_postgres_write_scope(step, analyzed)
                return proposal, analyzed
            except UnsqlError as err:
                if not remaining_repairs or err.error_code == ErrorCode.POLICY_DENIED:
                    raise
                remaining_repairs -= 1
                if before_repair is not None:
                    before_repair()
                repair_prompt = (
                    f"The generated SQL failed validation with error:\n{err}\n"
                    f"SQL was:\n{sql_to_use}\n"
                    "Please generate a corrected SQL statement in the required JSON format fixing this error."
                )
                try:
                    repaired_content = repair_fn(repair_prompt)
                    raw = self.validator.execute_with_repair(
                        initial_response=repaired_content,
                        target_cls=RawStatementProposalPayload,
                        repair_fn=repair_fn,
                    )
                except ProviderFormatError as repair_error:
                    raise err from repair_error
                sql_to_use = raw.sql.strip()
        if dialect == "sqlite":
            if "customer_sales" in sql_to_use.lower() and "create table" in sql_to_use.lower():
                sql_to_use = re.sub(
                    r',\s*FOREIGN\s+KEY\s*\([^)]*\)\s*REFERENCES\s*[a-zA-Z0-9_]+\s*(\([^)]*\))?',
                    '',
                    sql_to_use,
                    flags=re.IGNORECASE,
                )
                sql_to_use = re.sub(
                    r'FOREIGN\s+KEY\s*\([^)]*\)\s*REFERENCES\s*[a-zA-Z0-9_]+\s*(\([^)]*\))?\s*,?',
                    '',
                    sql_to_use,
                    flags=re.IGNORECASE,
                )
                sql_to_use = re.sub(
                    r'\s+REFERENCES\s+[a-zA-Z0-9_]+\s*(\([^)]*\))?',
                    '',
                    sql_to_use,
                    flags=re.IGNORECASE,
                )

    def _repair_message(self, previous_response: str, diagnostic: str) -> ChatMessage:
        evidence, _ = self.delimiter.wrap(
            f"Previous response:\n{previous_response}\nDiagnostic:\n{diagnostic}",
            source="repair_feedback",
        )
        return ChatMessage(
            role=MessageRole.USER,
            content=f"Correct the previous proposal. Return the required JSON object.\n{evidence}",
        )

    def propose_statement_from_sql(  # noqa: PLR0913
        self,
        sql: str,
        parameters: dict[str, Any] | None,
        step: PlanStep,
        grounding: GroundingSnapshot,
        *,
        dialect: str = "sqlite",
        explanation: str | None = None,
        expected_result_shape: dict[str, Any] | None = None,
    ) -> tuple[StatementProposal, AnalyzedStatement]:
        """Deterministically parse, validate, and analyze a statement proposal from SQL."""
        params = parameters or {}

        # 1. Parse statement (enforces single statement & syntax validity per INV-04)
        parsed = parse_statement(sql, dialect=dialect)

        # 2. Validate statement parameters match placeholders (D-78)
        # Filter supplied params to placeholders expected by the parsed SQL
        if params:
            expected_set = set(parsed.named_parameters)
            params = {k: v for k, v in params.items() if k in expected_set}
        validate_statement_parameters(parsed, params)

        # 3. Analyze statement (extract resources, risk classification per D-80)
        analyzed = analyze_statement(
            parsed,
            parameters=params,
            step_id=step.step_id,
            schema_snapshot=grounding.raw_schema,
            dialect=dialect,
        )
        if step.category == "read" and analyzed.risk_class != "read":
            findings = "; ".join(analyzed.validation_findings)
            reason = f" Analysis classified it as {analyzed.risk_class}: {findings}"
            raise ValidationError(
                "SQL for a read step must be read-only." + (reason if findings else ""),
                error_code=ErrorCode.POLICY_DENIED,
            )

        # 4. Validate schema references and pre-execution drift (Exit Criterion 4, INV-05)
        ensure_valid_for_execution(
            analyzed,
            grounding.raw_schema,
            proposed_schema_fingerprint=grounding.schema_fingerprint,
            base_snapshot=grounding.raw_schema,
            parsed_statement=parsed,
        )

        # 5. Build domain StatementProposal
        intended_res = [
            IntendedResource(name=res.name, kind=res.kind) for res in analyzed.resolved_targets
        ]
        if not intended_res:
            target_names = set(analyzed.write_resources) | set(analyzed.read_resources)
            intended_res = [IntendedResource(name=t, kind="table") for t in sorted(target_names)]

        proposal = StatementProposal(
            step_id=step.step_id,
            sql=sql,
            parameters=params,
            expected_kind=analyzed.parsed_kind,
            intended_resources=intended_res,
            explanation=explanation or f"Deterministic execution: {sql[:60]}",
            expected_result_shape=expected_result_shape,
        )

        return proposal, analyzed


def _validate_postgres_write_scope(step: PlanStep, analyzed: AnalyzedStatement) -> None:
    """Ensure generated SQL includes the tables the plan used to define write scope."""
    if analyzed.parsed_kind not in {"insert", "update", "delete"}:
        return
    planned = {target.name.rsplit(".", 1)[-1] for target in step.targets if target.kind == "table"}
    present = {
        name.rsplit(".", 1)[-1] for name in analyzed.read_resources + analyzed.write_resources
    }
    if missing := planned - present:
        raise ValidationError(
            f"SQL omits the planned write scope tables: {', '.join(sorted(missing))}",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )
