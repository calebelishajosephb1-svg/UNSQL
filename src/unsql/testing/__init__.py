"""Deterministic test doubles, fake adapters, and harness primitives (Rank 8)."""

from __future__ import annotations

from unsql.testing.doubles import (
    Clock,
    FakeApprovalBroker,
    FakeClarificationBroker,
    FakeEngineAdapter,
    FrozenClock,
    IdSource,
    MemoryAuditStore,
    RecordingEventBus,
    ScriptedProvider,
    SequentialIdSource,
)

__all__ = [
    "Clock",
    "FakeApprovalBroker",
    "FakeClarificationBroker",
    "FakeEngineAdapter",
    "FrozenClock",
    "IdSource",
    "MemoryAuditStore",
    "RecordingEventBus",
    "ScriptedProvider",
    "SequentialIdSource",
]
