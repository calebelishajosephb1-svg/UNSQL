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

__all__ = [
    "FileFormat",
    "InspectionLimits",
    "InspectionReport",
    "MalformedRowRecord",
    "PathOperation",
    "PathPolicy",
    "PathResolutionResult",
    "SheetInfo",
    "compute_file_sha256",
    "default_export_dir",
    "find_symlink_component",
    "inspect_tabular_file",
    "iter_tabular_rows",
    "normalize_header_columns",
    "normalize_identifier",
    "resolve_export_path",
    "resolve_import_path",
]
