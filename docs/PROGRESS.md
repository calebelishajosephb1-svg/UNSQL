# UNSQL Engine Capability & Case Verification Progress

Code-analysis and deterministic offline test status across all 8 target engines (`MB-0001..MB-1062` + 100 native cases per engine, plus `CASES/FUNCTION_COVERAGE.md`).

- **PostgreSQL:** `MB-0001..MB-1062` & `PG-001..PG-100` & `FUNCTION_COVERAGE.md` (2,765 names) checked. Fixed `setweight` allowlist gap; GiST exclusion, `WITH ORDINALITY`, `jsonb_path_query`, partitioning, `ON CONFLICT ... WHERE`, `GROUPING SETS`, `tsvector`, `DISTINCT ON`, PL/pgSQL diagnostics verified offline.
- **MySQL:** `MB-0001..MB-1062` & `MY-001..MY-100` & `FUNCTION_COVERAGE.md` (467 names) checked. Fixed `JSON_TABLE` allowlist and `GET_LOCK`/firewall/crypto explicit denials; `ALTER INDEX ... INVISIBLE`, `WEIGHT_STRING`, `ON DUPLICATE KEY UPDATE`, recursive CTEs, windowing verified offline. Live container re-run pending.
- **MariaDB:** `MB-0001..MB-1062` & `MA-001..MA-100` & `FUNCTION_COVERAGE.md` (329 names) checked. Fixed `JSON_NORMALIZE`, `COLUMN_CREATE`/`COLUMN_GET`, `NEXT VALUE FOR`, and Oracle-compat/vector allowlists; `FOR SYSTEM_TIME`, `INTERSECT ALL`, `PERCENTILE_CONT` verified offline. Live container re-run pending.
- **SQL Server:** `MB-0001..MB-1062` & `MS-001..MS-100` & `FUNCTION_COVERAGE.md` (210 names) checked. Fixed `OPENJSON` CamelCase extraction (`open_j_s_o_n` -> `openjson`), `GENERATE_SERIES`, and `APPLOCK_*`/`OBJECT_DEFINITION` denials; `OUTPUT`, `TOP WITH TIES`, `TRY_CONVERT`, `GROUPING_ID` verified offline.
- **Oracle:** `MB-0001..MB-1062` & `OR-001..OR-100` & `FUNCTION_COVERAGE.md` (352 names) checked. Fixed `MERGE ... DELETE WHERE` parsing and Oracle SQL/vector/XML function allowlists + `DBMS_*`/`BFILENAME` denials; `CONNECT BY NOCYCLE`, `MATCH_RECOGNIZE`, `AS OF SCN`, `LISTAGG` verified offline. Live verification stays pending.
- **SQLite:** `MB-0001..MB-1062` & `SL-001..SL-100` & `FUNCTION_COVERAGE.md` (160 names) checked. Added FTS5/JSONB/percentile functions and `sqlite_log`/`sqlite_offset` denials; `STRICT`, `WITHOUT ROWID`, `json_each`, `EXCLUDE TIES`, `unixepoch` verified offline & live.
- **IBM Db2:** `MB-0001..MB-1062` & `DB-001..DB-100` & `FUNCTION_COVERAGE.md` (199 names) checked. Fixed `XMLTABLE` parsing (`x_m_l_table` -> `xmltable`), `FINAL TABLE (INSERT/UPDATE/DELETE)` write classification (never `read`), `DAYS_BETWEEN`/`COMPARE_DECFLOAT`, and `ENCRYPT` denial.
- **Access:** `MB-0001..MB-1062` & `AC-001..AC-100` & `FUNCTION_COVERAGE.md` (186 names) checked. Fixed `[identifier]` quoting in verifier, schema projection, `TRANSFORM`/`PARAMETERS`/`IIf`/`Switch`/`DSum` allowlists, and VBA host/DDE/filesystem (`MsgBox`, `Dir`, `DDE*`, etc.) denials.

## Exact Next Step (Awaiting Owner Input)
1. **Section 6 (Contributors):** Owner to provide the email for `calebelishajosephb1-svg` and approve `git filter-repo` history rewrite + force-push after mirror backup & tree-equality check.
2. **Section 7 (Release v1.0.0):** Owner to set `UNSQL_QUALIFIED_SHA` and configure npm Trusted Publishing before tagging `v1.0.0`.
3. **Section 8 (Website):** After Sections 6–7, copy `C:\Users\Caleb EJ\Downloads\unsql-website` to `website/`, fill verified release links/version, verify builds & layouts, rerun UNSQL tests, and push.
