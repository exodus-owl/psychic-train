"""Shared optimistic-concurrency revision guard (Step F slice F-2, P1)."""
from __future__ import annotations

MAX_SAFE_REVISION = 9007199254740991


class RevisionError(Exception):
    """Base error for revision checks."""


class RevisionValidationError(RevisionError):
    """Expected revision is not a nonnegative safe integer."""


class RevisionConflictError(RevisionError):
    """Expected revision does not match the current persisted revision."""

    def __init__(self, expected: int, current: int) -> None:
        super().__init__(f"revision conflict: expected {expected}, current {current}")
        self.expected = expected
        self.current = current


class RevisionOverflowError(RevisionError):
    """Current revision has reached MAX_SAFE_REVISION and cannot advance."""


def check_revision(expected: int, current: int) -> None:
    """Validate `expected` against `current`, raising a typed RevisionError on mismatch or overflow."""
    if type(expected) is not int or expected < 0 or expected > MAX_SAFE_REVISION:
        raise RevisionValidationError("revision must be a nonnegative safe integer")
    if expected != current:
        raise RevisionConflictError(expected, current)
    if expected == MAX_SAFE_REVISION:
        raise RevisionOverflowError("revision reached MAX_SAFE_REVISION")
