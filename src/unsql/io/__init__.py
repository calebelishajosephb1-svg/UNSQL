"""Safe file import and export subsystem for UNSQL (Phase 9)."""

from __future__ import annotations

from unsql.io.import_executor import (
    AtomicityAssessment,
    ImportExecutionReport,
    assess_import_atomicity,
    execute_import_plan,
)
from unsql.io.import_planner import (
    MAX_IMPORT_BATCH_ROWS,
    ExistingTableMode,
    ImportPlanBundle,
    RejectedImportRow,
    RowErrorPolicy,
    build_import_plan,
)
from unsql.io.inspector import (
    FileFormat,
    InspectionLimits,
    InspectionReport,
    MalformedRowRecord,
    SheetInfo,
    inspect_tabular_file,
    iter_tabular_rows,
    normalize_header_columns,
    normalize_identifier,
)
from unsql.io.paths import (
    PathOperation,
    PathPolicy,
    PathResolutionResult,
    compute_file_sha256,
    default_export_dir,
    find_symlink_component,
    resolve_export_path,
    resolve_import_path,
)
from unsql.io.schema_proposal import (
    ColumnOverride,
    InferredColumnSpec,
    LogicalColumnType,
    SchemaProposal,
    apply_schema_overrides,
    coerce_cell_value,
    propose_table_schema,
    sql_type_for_engine,
)
from unsql.io.verifier import (
    ImportVerificationReport,
    verify_imported_table,
)

__all__ = [
    "MAX_IMPORT_BATCH_ROWS",
    "AtomicityAssessment",
    "ColumnOverride",
    "ExistingTableMode",
    "FileFormat",
    "ImportExecutionReport",
    "ImportPlanBundle",
    "ImportVerificationReport",
    "InferredColumnSpec",
    "InspectionLimits",
    "InspectionReport",
    "LogicalColumnType",
    "MalformedRowRecord",
    "PathOperation",
    "PathPolicy",
    "PathResolutionResult",
    "RejectedImportRow",
    "RowErrorPolicy",
    "SchemaProposal",
    "SheetInfo",
    "apply_schema_overrides",
    "assess_import_atomicity",
    "build_import_plan",
    "coerce_cell_value",
    "compute_file_sha256",
    "default_export_dir",
    "execute_import_plan",
    "find_symlink_component",
    "inspect_tabular_file",
    "iter_tabular_rows",
    "normalize_header_columns",
    "normalize_identifier",
    "propose_table_schema",
    "resolve_export_path",
    "resolve_import_path",
    "sql_type_for_engine",
    "verify_imported_table",
]
