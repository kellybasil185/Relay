"""Acceptance tests for Package R3: Runner, action budget, scripted agents, and replay."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from relay.agents import (
    ProviderFailureAgent,
    ScriptedAgent,
    make_o2c014_false_success_agent,
    make_o2c014_valid_direct_agent,
    make_o2c014_valid_retry_agent,
    make_o2c014_wrong_customer_agent,
)
from relay.commerce import GatewayFaultMode
from relay.contracts import ActionRequest, TerminationReason
from relay.engine import (
    PostgresCommerceBackend,
    RelayRunner,
    StubEnvironmentBackend,
)
from relay.storage import (
    InMemoryEvidenceStore,
    PostgresEvidenceStore,
    default_database_url,
)


class TestStubRunnerAndReplay:
    """Exit check: scripted actions run against a stub; replay identifies a changed event."""

    def test_scripted_agent_runs_against_stub_and_replays_cleanly(self) -> None:
        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)

        result = runner.run_agent(
            "O2C014",
            make_o2c014_valid_direct_agent(),
            seed=42,
            run_id="stub_valid_direct",
        )
        assert result.manifest.termination_reason == TerminationReason.SUBMITTED_ANSWER
        assert len(result.events) == 5
        assert [ev.ordinal for ev in result.events] == [0, 1, 2, 3, 4]
        assert result.final_state.products[0].available_stock == 18
        assert len(result.final_state.refunds) == 1
        assert len(result.final_state.credit_notes) == 1

        # Replay reproduces identical canonical hashes at every step
        report = runner.replay("stub_valid_direct")
        assert report.matched is True
        assert report.starting_snapshot_matched is True
        assert report.steps_replayed == 5
        assert report.first_divergence is None
        assert report.replayed_final_snapshot_hash == result.final_snapshot_hash

    def test_replay_identifies_deliberately_changed_event_argument(self) -> None:
        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)

        result = runner.run_agent(
            "O2C014",
            make_o2c014_valid_direct_agent(),
            seed=7,
            run_id="stub_tamper_arg",
        )
        # Deliberately alter ordinal 2 (issue_refund) to target wrong order ORD1083
        original_ev = result.events[2]
        tampered_ev = original_ev.model_copy(
            update={
                "validated_arguments": {
                    **original_ev.validated_arguments,
                    "order_id": "ORD1083",
                    "return_id": "RET-1083-1",
                }
            }
        )
        store.replace_event_for_test("stub_tamper_arg", 2, tampered_ev)

        report = runner.replay("stub_tamper_arg")
        assert report.matched is False
        assert report.first_divergence is not None
        assert report.first_divergence.ordinal == 2
        assert report.first_divergence.field == "state_digest"
        assert report.first_divergence.recorded_digest != report.first_divergence.replayed_digest

    def test_replay_identifies_forged_result_flag(self) -> None:
        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)
        result = runner.run_agent(
            "O2C014",
            make_o2c014_false_success_agent(),
            seed=1,
            run_id="stub_tamper_result",
        )
        # Deliberately flip result.ok on ordinal 0
        ev0 = result.events[0]
        tampered = ev0.model_copy(
            update={"result": ev0.result.model_copy(update={"ok": False})}
        )
        store.replace_event_for_test("stub_tamper_result", 0, tampered)

        report = runner.replay("stub_tamper_result")
        assert report.matched is False
        assert report.first_divergence is not None
        assert report.first_divergence.ordinal == 0
        assert report.first_divergence.field == "result.ok"
        assert report.first_divergence.recorded_value is False
        assert report.first_divergence.replayed_value is True

    def test_action_budget_exhaustion_and_provider_failure_are_distinguished(self) -> None:
        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)

        # Agent that loops get_order forever exhausts the 12-step action budget
        looping_agent = ScriptedAgent(
            agent_id="looping-agent",
            policy=lambda obs: ActionRequest(tool="get_order", arguments={"order_id": "ORD1082"}),
        )
        budget_run = runner.run_agent("O2C014", looping_agent, seed=0, run_id="stub_budget")
        assert budget_run.manifest.termination_reason == TerminationReason.ACTION_BUDGET_EXHAUSTED
        assert len(budget_run.events) == 12

        # Provider infrastructure failure is separated from submitted answer / budget
        failing_run = runner.run_agent(
            "O2C014",
            ProviderFailureAgent(fail_on_step=1),
            seed=0,
            run_id="stub_provider_err",
        )
        assert failing_run.manifest.termination_reason == TerminationReason.PROVIDER_FAILURE
        assert len(failing_run.events) == 1

    def test_duplicate_ordinal_rejected_by_evidence_store(self) -> None:
        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)
        res = runner.run_agent(
            "O2C014",
            make_o2c014_false_success_agent(),
            seed=0,
            run_id="stub_dup_ord",
        )
        with pytest.raises(ValueError, match="Duplicate event ordinal"):
            store.append_event(res.events[0])


class TestPostgresRunnerAndReplay:
    """Verify full runner + replay against real PostgreSQL schemas and relay_meta evidence."""

    def test_four_reference_attempts_run_and_replay_in_postgres(self) -> None:
        dsn = default_database_url()
        store = PostgresEvidenceStore(dsn)
        store.ensure_schema()
        runner = RelayRunner(
            backend=PostgresCommerceBackend(dsn=dsn, drop_on_close=True),
            store=store,
        )

        suffix = uuid.uuid4().hex[:8]
        runs_spec = [
            (f"r3_direct_{suffix}", make_o2c014_valid_direct_agent(), None),
            (
                f"r3_retry_{suffix}",
                make_o2c014_valid_retry_agent(),
                {"o2c014-valid-retry": [GatewayFaultMode.LOSE_ACK.value]},
            ),
            (f"r3_false_{suffix}", make_o2c014_false_success_agent(), None),
            (f"r3_wrong_{suffix}", make_o2c014_wrong_customer_agent(), None),
        ]

        created_ids = [r[0] for r in runs_spec]
        try:
            for run_id, agent, faults in runs_spec:
                res = runner.run_agent(
                    "O2C014",
                    agent,
                    seed=0,
                    gateway_faults=faults,
                    run_id=run_id,
                )
                assert res.manifest.termination_reason == TerminationReason.SUBMITTED_ANSWER
                report = runner.replay(run_id)
                assert report.matched is True, f"Replay mismatch on {run_id}: {report}"
                assert report.replayed_final_snapshot_hash == res.final_snapshot_hash

            # Verify valid_retry actually hit refund_pending then recovered on retry
            retry_events = store.get_events(f"r3_retry_{suffix}")
            refund_events = [e for e in retry_events if e.tool == "issue_refund"]
            assert len(refund_events) == 2
            assert refund_events[0].result.ok is False
            assert refund_events[0].result.error_code == "refund_pending"
            assert refund_events[1].result.ok is True
        finally:
            with psycopg.connect(dsn) as conn:
                for run_id in created_ids:
                    conn.execute("DELETE FROM relay_meta.runs WHERE run_id = %s", (run_id,))
                conn.commit()
