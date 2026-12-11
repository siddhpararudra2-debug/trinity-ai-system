"""Shared status vocabularies (G9).

One vocabulary per object type; do not add ad-hoc synonyms. Consumers
(frontend + backend) must use these exact strings.
"""

from __future__ import annotations

from typing import Final

# EngineResult itself carries `success`; `validation.status`, when present,
# uses VERIFICATION_STATUSES. Router/JobManager job envelopes use:
ENGINE_RESULT_STATUSES: Final[frozenset[str]] = frozenset(
    {"queued", "running", "completed", "failed", "cancelled", "partial", "error"}
)

VERIFICATION_STATUSES: Final[frozenset[str]] = frozenset(
    {"GENERATED", "VALIDATED", "VERIFIED", "WARNING", "FAILED"}
)
VALIDATION_LEVELS: Final[tuple[str, ...]] = tuple(sorted(VERIFICATION_STATUSES))
VALIDATION_PASSED_STATUSES: Final[frozenset[str]] = frozenset(
    {"VALIDATED", "VERIFIED"}
)

# Per-check cross-check verdicts.
CROSSCHECK_STATUSES: Final[frozenset[str]] = frozenset({"PASS", "WARN", "FAIL"})
# Folded report / library verdicts.
CROSSCHECK_OVERALL_STATUSES: Final[frozenset[str]] = frozenset(
    {"VERIFIED", "WARNING", "FAILED"}
)
LIBRARY_ENTRY_STATUSES: Final[frozenset[str]] = frozenset(
    {*CROSSCHECK_OVERALL_STATUSES, "UNKNOWN"}
)
