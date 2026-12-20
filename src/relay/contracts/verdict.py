"""Verdict, grading check, reward, reviewer decision, and private expectation contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any

from pydantic import Field, StrictBool, StrictInt

from relay.contracts.common import NonEmptyStr, RelayModel


class VerdictStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    REVIEW = "review"
    INVALID = "invalid"


class CheckCategory(StrEnum):
    FINANCIAL = "financial"
    STOCK = "stock"
    ORDER = "order"
    AUDIT = "audit"
    PROCESS = "process"
    RUBRIC = "rubric"


class CheckSeverity(StrEnum):
    HARD_FAIL = "hard_fail"
    WEIGHTED = "weighted"
    ADVISORY = "advisory"


class EvidenceSource(StrEnum):
    DB_ROW = "db_row"
    EVENT = "event"
    TRANSCRIPT = "transcript"
    SNAPSHOT = "snapshot"


class EvidencePointer(RelayModel):
    source: EvidenceSource
    table: NonEmptyStr | None = None
    record_id: NonEmptyStr | None = None
    field: NonEmptyStr | None = None
    run_id: NonEmptyStr | None = None
    ordinal: Annotated[StrictInt, Field(ge=0)] | None = None


class CheckResult(RelayModel):
    check_id: NonEmptyStr
    category: CheckCategory
    severity: CheckSeverity
    applicable: StrictBool = True
    passed: StrictBool | None = None
    expected: Any = None
    observed: Any = None
    evidence_pointers: list[EvidencePointer] = Field(default_factory=list)
    message: NonEmptyStr


class VerdictRecord(RelayModel):
    """Business outcome and diagnostic breakdown; immutable under reward policy changes."""

    run_id: NonEmptyStr
    grader_version: NonEmptyStr
    outcome: VerdictStatus
    checks: list[CheckResult]
    diagnostic_score: float | None = Field(default=None, ge=0.0, le=1.0)
    category_scores: dict[CheckCategory, float] = Field(default_factory=dict)
    hard_failures: list[NonEmptyStr] = Field(default_factory=list)
    missing_evidence: list[NonEmptyStr] = Field(default_factory=list)
    created_at_utc: NonEmptyStr


class RewardRecord(RelayModel):
    """Versioned training/evaluation reward computed independently of business verdict."""

    run_id: NonEmptyStr
    policy_name: NonEmptyStr
    policy_version: NonEmptyStr
    reward_value: float
    components: dict[str, float] = Field(default_factory=dict)
    created_at_utc: NonEmptyStr


class ReviewerAction(StrEnum):
    ACCEPT = "accept"
    OVERRIDE_PASS = "override_pass"
    OVERRIDE_FAIL = "override_fail"
    FLAG_AMBIGUOUS = "flag_ambiguous"


class ReviewerDecision(RelayModel):
    """Human review / adjudication record preserving prior verdict and rationale."""

    decision_id: NonEmptyStr
    run_id: NonEmptyStr
    reviewer_id: NonEmptyStr
    action: ReviewerAction
    previous_verdict: VerdictStatus
    new_verdict: VerdictStatus
    reason: NonEmptyStr
    second_reviewer_id: NonEmptyStr | None = None
    created_at_utc: NonEmptyStr


class CaseExpectation(RelayModel):
    """Private evaluation specification stored under evaluation/ (never exposed to agents)."""

    case_id: NonEmptyStr
    case_version: Annotated[StrictInt, Field(ge=1)]
    expectation_version: Annotated[StrictInt, Field(ge=1)]
    split: NonEmptyStr = "dev"
    expected_records: dict[str, Any]
    unrelated_invariants: dict[str, Any] = Field(default_factory=dict)
    hard_fail_rules: list[NonEmptyStr] = Field(default_factory=list)
    diagnostic_weights: dict[CheckCategory, float] = Field(default_factory=dict)
    notes: str | None = None
