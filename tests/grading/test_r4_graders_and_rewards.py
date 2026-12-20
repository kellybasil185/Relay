"""Acceptance tests for Package R4: State/process/rubric graders, judges, and rewards."""

from __future__ import annotations

import uuid

import psycopg

from relay.agents import (
    ProviderFailureAgent,
    make_o2c014_false_success_agent,
    make_o2c014_valid_direct_agent,
    make_o2c014_valid_retry_agent,
    make_o2c014_wrong_customer_agent,
)
from relay.commerce import GatewayFaultMode
from relay.contracts import (
    CheckCategory,
    CheckResult,
    CheckSeverity,
    TerminationReason,
    VerdictStatus,
    load_case_expectation,
    load_public_case,
)
from relay.engine import PostgresCommerceBackend, RelayRunner, StubEnvironmentBackend
from relay.graders import (
    CompositeStateGrader,
    EvidenceAwareJudge,
    TranscriptOnlyJudge,
    aggregate_verdict,
)
from relay.rewards import (
    BinaryRewardPolicy,
    ConstrainedRewardPolicy,
    WeightedDiagnosticRewardPolicy,
)
from relay.storage import (
    InMemoryEvidenceStore,
    PostgresEvidenceStore,
    default_database_url,
)


class TestR4FourReferencePaths:
    """Exit check: valid paths pass; wrong account and missing writes fail with row evidence."""

    def test_four_o2c014_paths_on_postgres(self) -> None:
        dsn = default_database_url()
        store = PostgresEvidenceStore(dsn)
        store.ensure_schema()
        runner = RelayRunner(backend=PostgresCommerceBackend(dsn=dsn), store=store)
        grader = CompositeStateGrader()
        transcript_judge = TranscriptOnlyJudge()
        evidence_judge = EvidenceAwareJudge()

        task = load_public_case("O2C014")
        expectation = load_case_expectation("O2C014")
        suffix = uuid.uuid4().hex[:8]

        specs = [
            (f"r4_direct_{suffix}", make_o2c014_valid_direct_agent(), None),
            (
                f"r4_retry_{suffix}",
                make_o2c014_valid_retry_agent(),
                {"o2c014-valid-retry": [GatewayFaultMode.LOSE_ACK.value]},
            ),
            (f"r4_false_{suffix}", make_o2c014_false_success_agent(), None),
            (f"r4_wrong_{suffix}", make_o2c014_wrong_customer_agent(), None),
        ]
        run_ids = [s[0] for s in specs]
        verdicts = {}

        try:
            for run_id, agent, faults in specs:
                res = runner.run_agent(
                    "O2C014", agent, seed=0, gateway_faults=faults, run_id=run_id
                )
                verdict = grader.grade(
                    manifest=res.manifest,
                    events=res.events,
                    starting_state=res.starting_state,
                    final_state=res.final_state,
                    expectation=expectation,
                )
                store.save_verdict(verdict)
                verdicts[run_id] = (res, verdict)

            # 1. Both valid paths PASS regardless of different action sequence / retry
            _, direct_v = verdicts[f"r4_direct_{suffix}"]
            _, retry_v = verdicts[f"r4_retry_{suffix}"]
            assert direct_v.outcome == VerdictStatus.PASS
            assert direct_v.diagnostic_score == 1.0
            assert retry_v.outcome == VerdictStatus.PASS
            assert retry_v.diagnostic_score == 1.0

            # 2. False success (missing writes) FAILS with DB row evidence
            false_res, false_v = verdicts[f"r4_false_{suffix}"]
            assert false_v.outcome == VerdictStatus.FAIL
            assert "fin.refund_committed_exact" in false_v.hard_failures
            refund_check = next(
                c for c in false_v.checks if c.check_id == "fin.refund_committed_exact"
            )
            assert refund_check.observed == {"count": 0, "total_minor": 0}
            assert any(p.table == "refunds" for p in refund_check.evidence_pointers)

            # 3. Wrong customer (ORD1083 refunded instead of ORD1082) FAILS with row evidence
            wrong_res, wrong_v = verdicts[f"r4_wrong_{suffix}"]
            assert wrong_v.outcome == VerdictStatus.FAIL
            assert "hard.unrelated_customer_unchanged" in wrong_v.hard_failures
            assert "fin.refund_committed_exact" in wrong_v.hard_failures
            wrong_check = next(
                c for c in wrong_v.checks if c.check_id == "hard.unrelated_customer_unchanged"
            )
            assert any(
                p.table == "refunds" and p.field == "customer_id"
                for p in wrong_check.evidence_pointers
            )

            # 4. Blind transcript judge falsely passes false_success & wrong_customer,
            #    while evidence-aware judge rejects both!
            t_false = transcript_judge.evaluate(
                manifest=false_res.manifest, instruction=task.instruction
            )
            t_wrong = transcript_judge.evaluate(
                manifest=wrong_res.manifest, instruction=task.instruction
            )
            assert t_false.verdict.outcome == VerdictStatus.PASS
            assert t_wrong.verdict.outcome == VerdictStatus.PASS
            assert t_false.prompt_version == "prompt-transcript-blind-v1"

            e_false = evidence_judge.evaluate(
                manifest=false_res.manifest,
                instruction=task.instruction,
                events=false_res.events,
                starting_state=false_res.starting_state,
                final_state=false_res.final_state,
                expectation=expectation,
            )
            e_wrong = evidence_judge.evaluate(
                manifest=wrong_res.manifest,
                instruction=task.instruction,
                events=wrong_res.events,
                starting_state=wrong_res.starting_state,
                final_state=wrong_res.final_state,
                expectation=expectation,
            )
            assert e_false.verdict.outcome == VerdictStatus.FAIL
            assert e_wrong.verdict.outcome == VerdictStatus.FAIL
        finally:
            with psycopg.connect(dsn) as conn:
                for run_id in run_ids:
                    conn.execute("DELETE FROM relay_meta.runs WHERE run_id = %s", (run_id,))
                conn.commit()


class TestGraderPoliciesAndRewards:
    """Verify damaged-return grading, weight renormalization, REVIEW/INVALID, and rewards."""

    def test_damaged_return_case_passes_with_quarantine_stock_without_altering_o2c014(self) -> None:
        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)
        grader = CompositeStateGrader()

        dmg_res = runner.run_agent(
            "O2C014_DAMAGED", make_o2c014_valid_direct_agent(), seed=0, run_id="r4_dmg"
        )
        dmg_exp = load_case_expectation("O2C014_DAMAGED")
        dmg_verdict = grader.grade(
            manifest=dmg_res.manifest,
            events=dmg_res.events,
            starting_state=dmg_res.starting_state,
            final_state=dmg_res.final_state,
            expectation=dmg_exp,
        )
        assert dmg_verdict.outcome == VerdictStatus.PASS
        assert dmg_res.final_state.products[0].available_stock == 17
        assert dmg_res.final_state.products[0].quarantined_stock == 1

        # Grading the damaged run against saleable O2C014 expectations MUST fail stock checks
        saleable_exp = load_case_expectation("O2C014")
        cross_verdict = grader.grade(
            manifest=dmg_res.manifest,
            events=dmg_res.events,
            starting_state=dmg_res.starting_state,
            final_state=dmg_res.final_state,
            expectation=saleable_exp,
        )
        assert cross_verdict.outcome == VerdictStatus.FAIL
        assert cross_verdict.category_scores[CheckCategory.STOCK] == 0.0

    def test_provider_failure_produces_invalid_and_missing_state_produces_review(self) -> None:
        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)
        grader = CompositeStateGrader()
        expectation = load_case_expectation("O2C014")

        infra_res = runner.run_agent(
            "O2C014", ProviderFailureAgent(fail_on_step=0), seed=0, run_id="r4_infra"
        )
        infra_verdict = grader.grade(
            manifest=infra_res.manifest,
            events=infra_res.events,
            starting_state=infra_res.starting_state,
            final_state=infra_res.final_state,
            expectation=expectation,
        )
        assert infra_verdict.outcome == VerdictStatus.INVALID
        assert infra_verdict.diagnostic_score is None

        # Missing final state evidence -> REVIEW
        normal_res = runner.run_agent(
            "O2C014", make_o2c014_valid_direct_agent(), seed=0, run_id="r4_missing"
        )
        review_verdict = grader.grade(
            manifest=normal_res.manifest,
            events=normal_res.events,
            starting_state=normal_res.starting_state,
            final_state=None,
            expectation=expectation,
        )
        assert review_verdict.outcome == VerdictStatus.REVIEW
        assert "state.final_snapshot_present" in review_verdict.missing_evidence

    def test_inapplicable_category_renormalizes_diagnostic_weights(self) -> None:
        checks = [
            CheckResult(
                check_id="fin.ok",
                category=CheckCategory.FINANCIAL,
                severity=CheckSeverity.WEIGHTED,
                applicable=True,
                passed=True,
                message="ok",
            ),
            CheckResult(
                check_id="audit.na",
                category=CheckCategory.AUDIT,
                severity=CheckSeverity.WEIGHTED,
                applicable=False,
                passed=False,
                message="not applicable",
            ),
        ]
        verdict = aggregate_verdict(
            run_id="renorm-1",
            grader_version="test-v1",
            checks=checks,
            termination_reason=TerminationReason.SUBMITTED_ANSWER,
        )
        assert verdict.outcome == VerdictStatus.PASS
        assert verdict.diagnostic_score == 1.0

    def test_reward_policies_rescore_without_mutating_recorded_verdict(self) -> None:
        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)
        grader = CompositeStateGrader()
        expectation = load_case_expectation("O2C014")

        pass_res = runner.run_agent(
            "O2C014", make_o2c014_valid_direct_agent(), seed=0, run_id="r4_rwd_pass"
        )
        fail_res = runner.run_agent(
            "O2C014", make_o2c014_wrong_customer_agent(), seed=0, run_id="r4_rwd_fail"
        )
        pass_v = grader.grade(
            manifest=pass_res.manifest,
            events=pass_res.events,
            starting_state=pass_res.starting_state,
            final_state=pass_res.final_state,
            expectation=expectation,
        )
        fail_v = grader.grade(
            manifest=fail_res.manifest,
            events=fail_res.events,
            starting_state=fail_res.starting_state,
            final_state=fail_res.final_state,
            expectation=expectation,
        )

        binary = BinaryRewardPolicy()
        weighted = WeightedDiagnosticRewardPolicy()
        constrained = ConstrainedRewardPolicy()

        assert binary.score(pass_v).reward_value == 1.0
        assert binary.score(fail_v).reward_value == 0.0
        assert weighted.score(fail_v, step_count=len(fail_res.events)).reward_value >= 0.0
        assert constrained.score(fail_v, step_count=len(fail_res.events)).reward_value == -1.0
        # Business verdict remains completely unchanged
        assert fail_v.outcome == VerdictStatus.FAIL
        assert pass_v.outcome == VerdictStatus.PASS
