"""Small explicit schema evidence for bounded-write tests."""

from unsql.domain.contracts import SchemaSnapshot, TableColumn, TableConstraint, TableMetadata
from unsql.domain.ids import ConnectionID


def unique_key_snapshot(table: str, key: str) -> SchemaSnapshot:
    column = TableColumn(name=key, data_type="INTEGER", nullable=False, sensitive=False)
    constraint = TableConstraint(
        name="test_key", type="primary_key", columns=[key],
        enforced=True, validated=True, deferrable=False, comparison_compatible=True,
    )
    metadata = TableMetadata(
        name=table, row_level_security=False, columns=[column], constraints=[constraint],
        indexes=[], object_fingerprint="a" * 64,
    )
    return SchemaSnapshot(
        connection_id=ConnectionID.generate().value,
        capture_time="2026-11-06T00:00:00Z",
        schema_fingerprint="0" * 64,
        tables=[metadata], views=[], triggers=[], routines=[], dependency_coverage_complete=True,
    )
