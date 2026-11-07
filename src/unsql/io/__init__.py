"""Safe file import and export subsystem for UNSQL (Phase 9)."""

from __future__ import annotations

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

__all__ = [
    "ColumnOverride",
    "FileFormat",
    "InferredColumnSpec",
    "InspectionLimits",
    "InspectionReport",
    "LogicalColumnType",
    "MalformedRowRecord",
    "PathOperation",
    "PathPolicy",
    "PathResolutionResult",
    "SchemaProposal",
    "SheetInfo",
    "apply_schema_overrides",
    "coerce_cell_value",
    "compute_file_sha256",
    "default_export_dir",
    "find_symlink_component",
    "inspect_tabular_file",
    "iter_tabular_rows",
    "normalize_header_columns",
    "normalize_identifier",
    "propose_table_schema",
    "resolve_export_path",
    "resolve_import_path",
    "sql_type_for_engine",
]
