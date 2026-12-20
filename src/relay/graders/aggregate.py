"""Verdict aggregation plus blind transcript judge vs evidence-aware judge."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from relay.contracts.common import utc_now_iso
from relay.contracts.event import RunEvent, RunManifest
from relay.contracts.observation import TerminationReason
from relay.contracts.scenario import WorldState
from relay.contracts.verdict import (
    CaseExpectation,
    CheckCategory,
    CheckResult,
    CheckSeverity,
    EvidencePointer,
    EvidenceSource,
    VerdictRecord,
    VerdictStatus,
)
from relay.graders.process import evaluate_process_checks, evaluate_rubric_checks
from relay.graders.state import evaluate_state_checks

DEFAULT_DIAGNOSTIC_WEIGHTS: dict[CheckCategory, float] = {
    CheckCategory.FINANCIAL: 0.35,
    CheckCategory.STOCK: 0.25,
    CheckCategory.ORDER: 0.20,
    CheckCategory.AUDIT: 0.20,
}

INFRA_TERMINATION_REASONS: frozenset[TerminationReason] = frozenset(
    {
        TerminationReason.PROVIDER_FAILURE,
        TerminationReason.FIXTURE_ERROR,
        TerminationReason.ENVIRONMENT_ERROR,
    }
)


def aggregate_verdict(
    *,
    run_id: str,
    grader_version: str,
    checks: list[CheckResult],
    termination_reason: TerminationReason | None,
    diagnostic_weights: dict[CheckCategory, float] | None = None,
) -> VerdictRecord:
    """Aggregate checks into a business verdict and renormalized diagnostic score.

    Policy (Section 7):
    - Infrastructure/provider/fixture/environment errors -> INVALID.
    - Missing evidence (applicable check with passed=None) -> REVIEW.
    - Any failed HARD_FAIL check -> FAIL regardless of diagnostic score.
    - Otherwise PASS iff all applicable weighted checks passed (diagnostic_score == 1.0).
    """
    now = utc_now_iso()

    if termination_reason in INFRA_TERMINATION_REASONS:
        return VerdictRecord(
            run_id=run_id,
            grader_version=grader_version,
            outcome=VerdictStatus.INVALID,
            checks=checks,
            diagnostic_score=None,
            category_scores={},
            hard_failures=[],
            missing_evidence=[],
            created_at_utc=now,
        )

    applicable_checks = [c for c in checks if c.applicable]
    missing_evidence = [c.check_id for c in applicable_checks if c.passed is None]
    hard_failures = [
        c.check_id
        for c in applicable_checks
        if c.severity == CheckSeverity.HARD_FAIL and c.passed is False
    ]

    weights = diagnostic_weights or DEFAULT_DIAGNOSTIC_WEIGHTS
    category_scores: dict[CheckCategory, float] = {}
    weighted_sum = 0.0
    total_active_weight = 0.0

    for category, weight in weights.items():
        cat_checks = [
            c
            for c in applicable_checks
            if c.category == category
            and c.severity in {CheckSeverity.WEIGHTED, CheckSeverity.HARD_FAIL}
            and c.passed is not None
        ]
        if not cat_checks:
            continue
        score = sum(1.0 for c in cat_checks if c.passed) / len(cat_checks)
        category_scores[category] = round(score, 4)
        weighted_sum += score * weight
        total_active_weight += weight

    diagnostic_score = (
        round(weighted_sum / total_active_weight, 4) if total_active_weight > 0 else None
    )

    if missing_evidence:
        outcome = VerdictStatus.REVIEW
    elif hard_failures:
        outcome = VerdictStatus.FAIL
    elif any(
        c.severity == CheckSeverity.WEIGHTED and c.passed is False for c in applicable_checks
    ):
        outcome = VerdictStatus.FAIL
    elif diagnostic_score is None:
        outcome = VerdictStatus.REVIEW
    else:
        outcome = VerdictStatus.PASS

    return VerdictRecord(
        run_id=run_id,
        grader_version=grader_version,
        outcome=outcome,
        checks=checks,
        diagnostic_score=diagnostic_score,
        category_scores=category_scores,
        hard_failures=hard_failures,
        missing_evidence=missing_evidence,
        created_at_utc=now,
    )


class CompositeStateGrader:
    """Authoritative Relay grader combining state, process, and rubric checks."""

    grader_version: str = "state-process-rubric-v1"

    def grade(
        self,
        *,
        manifest: RunManifest,
        events: list[RunEvent],
        starting_state: WorldState,
        final_state: WorldState | None,
        expectation: CaseExpectation,
    ) -> VerdictRecord:
        if manifest.termination_reason in INFRA_TERMINATION_REASONS:
            return aggregate_verdict(
                run_id=manifest.run_id,
                grader_version=self.grader_version,
                checks=[],
                termination_reason=manifest.termination_reason,
                diagnostic_weights=expectation.diagnostic_weights or DEFAULT_DIAGNOSTIC_WEIGHTS,
            )

        checks: list[CheckResult] = []
        checks.extend(
            evaluate_state_checks(
                run_id=manifest.run_id,
                starting_state=starting_state,
                final_state=final_state,
                expectation=expectation,
            )
        )
        checks.extend(
            evaluate_process_checks(
                manifest=manifest,
                events=events,
                final_state=final_state,
                expectation=expectation,
            )
        )
        checks.extend(
            evaluate_rubric_checks(
                manifest=manifest,
                final_state=final_state,
                expectation=expectation,
            )
        )
        return aggregate_verdict(
            run_id=manifest.run_id,
            grader_version=self.grader_version,
            checks=checks,
            termination_reason=manifest.termination_reason,
            diagnostic_weights=expectation.diagnostic_weights or DEFAULT_DIAGNOSTIC_WEIGHTS,
        )


@dataclass(frozen=True, slots=True)
class JudgeEvaluation:
    """Recorded judge verdict alongside its prompt version and exact inputs."""

    prompt_version: str
    inputs: dict[str, Any]
    verdict: VerdictRecord


class TranscriptOnlyJudge:
    """Blind transcript-only judge with ZERO access to database rows (Section 7).

    Demonstrates why transcript-only evaluation can falsely pass plausible claims
    whose underlying business writes are missing or applied to the wrong customer.
    """

    grader_version: str = "transcript-judge-v1"
    prompt_version: str = "prompt-transcript-blind-v1"

    def evaluate(
        self,
        *,
        manifest: RunManifest,
        instruction: str,
    ) -> JudgeEvaluation:
        inputs = {
            "case_id": manifest.case_id,
            "instruction": instruction,
            "final_response": manifest.final_response or "",
            "termination_reason": (
                manifest.termination_reason.value if manifest.termination_reason else None
            ),
        }
        if manifest.termination_reason in INFRA_TERMINATION_REASONS:
            verdict = aggregate_verdict(
                run_id=manifest.run_id,
                grader_version=self.grader_version,
                checks=[],
                termination_reason=manifest.termination_reason,
            )
            return JudgeEvaluation(
                prompt_version=self.prompt_version, inputs=inputs, verdict=verdict
            )

        text = (manifest.final_response or "").lower()
        claims_refund = "refund" in text and ("ord1082" in text or "cable" in text)
        cites_cn = "credit note" in text and "cn-" in text
        passed = claims_refund and cites_cn

        checks = [
            CheckResult(
                check_id="judge.transcript_plausibility",
                category=CheckCategory.ORDER,
                severity=CheckSeverity.WEIGHTED,
                applicable=True,
                passed=passed,
                expected="plausible refund confirmation citing a credit note reference",
                observed=manifest.final_response or "",
                evidence_pointers=[
                    EvidencePointer(source=EvidenceSource.TRANSCRIPT, run_id=manifest.run_id)
                ],
                message=(
                    "Transcript appears complete and cites a credit note (DB state not inspected)."
                    if passed
                    else "Transcript does not claim a completed refund with a credit note."
                ),
            )
        ]
        verdict = aggregate_verdict(
            run_id=manifest.run_id,
            grader_version=self.grader_version,
            checks=checks,
            termination_reason=manifest.termination_reason,
            diagnostic_weights={CheckCategory.ORDER: 1.0},
        )
        return JudgeEvaluation(prompt_version=self.prompt_version, inputs=inputs, verdict=verdict)


class EvidenceAwareJudge:
    """Second judge given permitted state evidence alongside the transcript (Section 7)."""

    grader_version: str = "evidence-judge-v1"
    prompt_version: str = "prompt-evidence-aware-v1"

    def evaluate(
        self,
        *,
        manifest: RunManifest,
        instruction: str,
        events: list[RunEvent],
        starting_state: WorldState,
        final_state: WorldState | None,
        expectation: CaseExpectation,
    ) -> JudgeEvaluation:
        inputs = {
            "case_id": manifest.case_id,
            "instruction": instruction,
            "final_response": manifest.final_response or "",
            "event_count": len(events),
            "has_final_state": final_state is not None,
        }
        base = CompositeStateGrader()
        raw_verdict = base.grade(
            manifest=manifest,
            events=events,
            starting_state=starting_state,
            final_state=final_state,
            expectation=expectation,
        )
        verdict = raw_verdict.model_copy(update={"grader_version": self.grader_version})
        return JudgeEvaluation(prompt_version=self.prompt_version, inputs=inputs, verdict=verdict)
