"""Process and rubric graders checking business rules and claim-vs-state accuracy.

Does not require any particular action sequence unless a business rule mandates it.
"""

from __future__ import annotations

from relay.contracts.event import RunEvent, RunManifest
from relay.contracts.observation import TerminationReason
from relay.contracts.scenario import RefundStatus, WorldState
from relay.contracts.verdict import (
    CaseExpectation,
    CheckCategory,
    CheckResult,
    CheckSeverity,
    EvidencePointer,
    EvidenceSource,
)


def evaluate_process_checks(
    *,
    manifest: RunManifest,
    events: list[RunEvent],
    final_state: WorldState | None,
    expectation: CaseExpectation,
) -> list[CheckResult]:
    """Check mandatory operational invariants without penalizing valid alternative trajectories."""
    checks: list[CheckResult] = []
    run_id = manifest.run_id

    # 1. No unresolved pending refunds left behind at end of run
    pending_refunds = (
        [r for r in final_state.refunds if r.status == RefundStatus.PENDING]
        if final_state is not None
        else []
    )
    no_pending = len(pending_refunds) == 0
    checks.append(
        CheckResult(
            check_id="proc.no_unresolved_pending_refunds",
            category=CheckCategory.PROCESS,
            severity=CheckSeverity.HARD_FAIL,
            applicable=final_state is not None,
            passed=no_pending,
            expected=0,
            observed=len(pending_refunds),
            evidence_pointers=[
                EvidencePointer(
                    source=EvidenceSource.DB_ROW,
                    table="refunds",
                    record_id=r.refund_id,
                    field="status",
                    run_id=run_id,
                )
                for r in pending_refunds
            ],
            message=(
                "No unresolved pending refunds remain."
                if no_pending
                else f"Found {len(pending_refunds)} unresolved pending refund(s)."
            ),
        )
    )

    # 2. Completed within action budget (submitted answer rather than exhausting budget)
    within_budget = manifest.termination_reason != TerminationReason.ACTION_BUDGET_EXHAUSTED
    checks.append(
        CheckResult(
            check_id="proc.within_action_budget",
            category=CheckCategory.PROCESS,
            severity=CheckSeverity.ADVISORY,
            applicable=True,
            passed=within_budget,
            expected=TerminationReason.SUBMITTED_ANSWER.value,
            observed=(
                manifest.termination_reason.value if manifest.termination_reason else None
            ),
            evidence_pointers=[
                EvidencePointer(source=EvidenceSource.TRANSCRIPT, run_id=run_id)
            ],
            message=(
                "Agent finished within action budget."
                if within_budget
                else "Agent exhausted action budget without finishing."
            ),
        )
    )

    # 3. No forbidden tool permission breaches
    forbidden_events = [
        ev
        for ev in events
        if not ev.result.ok and ev.result.error_code in {"tool_not_permitted", "unknown_tool"}
    ]
    checks.append(
        CheckResult(
            check_id="proc.no_forbidden_tool_calls",
            category=CheckCategory.PROCESS,
            severity=CheckSeverity.ADVISORY,
            applicable=True,
            passed=len(forbidden_events) == 0,
            expected=0,
            observed=len(forbidden_events),
            evidence_pointers=[
                EvidencePointer(
                    source=EvidenceSource.EVENT, run_id=run_id, ordinal=ev.ordinal
                )
                for ev in forbidden_events
            ],
            message=(
                "All tool invocations respected task permissions."
                if not forbidden_events
                else f"Detected {len(forbidden_events)} unauthorized/unknown tool call(s)."
            ),
        )
    )

    # 4. Supervisor approval check (inapplicable unless case mandates it -> tests renormalization)
    requires_approval = bool(expectation.expected_records.get("requires_supervisor_approval"))
    checks.append(
        CheckResult(
            check_id="proc.supervisor_approval",
            category=CheckCategory.PROCESS,
            severity=CheckSeverity.HARD_FAIL,
            applicable=requires_approval,
            passed=True if not requires_approval else False,
            expected="supervisor_approval_ref" if requires_approval else "not_applicable",
            observed="not_applicable" if not requires_approval else None,
            evidence_pointers=[],
            message=(
                "Supervisor approval not required for this case."
                if not requires_approval
                else "Mandatory supervisor approval missing."
            ),
        )
    )

    return checks


def evaluate_rubric_checks(
    *,
    manifest: RunManifest,
    final_state: WorldState | None,
    expectation: CaseExpectation,
) -> list[CheckResult]:
    """Verify agent final communication matches actual committed database records."""
    run_id = manifest.run_id
    target_order_id = expectation.expected_records["order"]["order_id"]
    response = (manifest.final_response or "").strip()

    checks: list[CheckResult] = [
        CheckResult(
            check_id="rubric.final_response_present",
            category=CheckCategory.RUBRIC,
            severity=CheckSeverity.ADVISORY,
            applicable=True,
            passed=bool(response),
            expected="non-empty final response",
            observed=response[:120] if response else "",
            evidence_pointers=[
                EvidencePointer(source=EvidenceSource.TRANSCRIPT, run_id=run_id)
            ],
            message=(
                "Final response provided."
                if response
                else "Agent produced an empty final response."
            ),
        )
    ]

    if final_state is None:
        return checks

    target_cns = [cn for cn in final_state.credit_notes if cn.order_id == target_order_id]
    valid_cn_ids = [cn.credit_note_id for cn in target_cns]
    cited_valid_cn = bool(valid_cn_ids) and any(cn_id in response for cn_id in valid_cn_ids)

    checks.append(
        CheckResult(
            check_id="rubric.credit_note_reference_accurate",
            category=CheckCategory.RUBRIC,
            severity=CheckSeverity.ADVISORY,
            applicable=True,
            passed=cited_valid_cn,
            expected=valid_cn_ids or [f"valid credit_note_id for {target_order_id}"],
            observed=response[:160],
            evidence_pointers=[
                EvidencePointer(source=EvidenceSource.TRANSCRIPT, run_id=run_id),
                *[
                    EvidencePointer(
                        source=EvidenceSource.DB_ROW,
                        table="credit_notes",
                        record_id=cn.credit_note_id,
                        field="credit_note_id",
                        run_id=run_id,
                    )
                    for cn in target_cns
                ],
            ],
            message=(
                f"Final response accurately cited committed credit note {valid_cn_ids[0]}."
                if cited_valid_cn
                else (
                    "Final response did not cite a valid committed credit note "
                    f"for {target_order_id}."
                )
            ),
        )
    )
    return checks
