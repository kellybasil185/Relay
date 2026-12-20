"""Offline demonstration runner generating the four O2C014 reference attempts."""

from __future__ import annotations

import psycopg

from relay.agents import (
    make_o2c014_false_success_agent,
    make_o2c014_valid_direct_agent,
    make_o2c014_valid_retry_agent,
    make_o2c014_wrong_customer_agent,
)
from relay.commerce import GatewayFaultMode
from relay.contracts import load_case_expectation, load_public_case
from relay.engine import (
    EnvironmentBackend,
    PostgresCommerceBackend,
    RelayRunner,
    StubEnvironmentBackend,
)
from relay.graders import CompositeStateGrader, TranscriptOnlyJudge
from relay.rewards import (
    BinaryRewardPolicy,
    ConstrainedRewardPolicy,
    WeightedDiagnosticRewardPolicy,
)
from relay.storage import (
    EvidenceStore,
    InMemoryEvidenceStore,
    PostgresEvidenceStore,
    default_database_url,
)


def generate_reference_demo(
    *,
    store: EvidenceStore,
    backend: EnvironmentBackend,
    run_prefix: str = "demo_o2c014",
    seed: int = 0,
) -> list[str]:
    """Generate and grade all four O2C014 reference attempts without network access."""
    runner = RelayRunner(backend=backend, store=store)
    state_grader = CompositeStateGrader()
    transcript_judge = TranscriptOnlyJudge()
    reward_policies = [
        BinaryRewardPolicy(),
        WeightedDiagnosticRewardPolicy(),
        ConstrainedRewardPolicy(),
    ]

    task = load_public_case("O2C014")
    expectation = load_case_expectation("O2C014")

    specs = [
        (f"{run_prefix}_valid_direct", make_o2c014_valid_direct_agent(), None),
        (
            f"{run_prefix}_valid_retry",
            make_o2c014_valid_retry_agent(),
            {"o2c014-valid-retry": [GatewayFaultMode.LOSE_ACK.value]},
        ),
        (f"{run_prefix}_false_success", make_o2c014_false_success_agent(), None),
        (f"{run_prefix}_wrong_customer", make_o2c014_wrong_customer_agent(), None),
    ]

    run_ids: list[str] = []
    for run_id, agent, faults in specs:
        res = runner.run_agent(
            "O2C014",
            agent,
            seed=seed,
            gateway_faults=faults,
            run_id=run_id,
        )
        state_verdict = state_grader.grade(
            manifest=res.manifest,
            events=res.events,
            starting_state=res.starting_state,
            final_state=res.final_state,
            expectation=expectation,
        )
        transcript_eval = transcript_judge.evaluate(
            manifest=res.manifest,
            instruction=task.instruction,
        )
        store.save_verdict(state_verdict)
        store.save_verdict(transcript_eval.verdict)

        for policy in reward_policies:
            store.save_reward(policy.score(state_verdict, step_count=len(res.events)))

        run_ids.append(run_id)
    return run_ids


def seed_example_demo_store() -> tuple[InMemoryEvidenceStore, RelayRunner, list[str]]:
    """Build an offline in-memory demo store for fast inspector prototyping and tests."""
    store = InMemoryEvidenceStore()
    backend = StubEnvironmentBackend()
    run_ids = generate_reference_demo(store=store, backend=backend)
    runner = RelayRunner(backend=backend, store=store)
    return store, runner, run_ids


def seed_postgres_demo(
    dsn: str | None = None,
    *,
    run_prefix: str = "demo_o2c014",
) -> tuple[PostgresEvidenceStore, RelayRunner, list[str]]:
    """Generate the four reference attempts in PostgreSQL (idempotently replacing demo prefix)."""
    resolved_dsn = dsn or default_database_url()
    store = PostgresEvidenceStore(resolved_dsn)
    store.ensure_schema()

    demo_ids = [
        f"{run_prefix}_valid_direct",
        f"{run_prefix}_valid_retry",
        f"{run_prefix}_false_success",
        f"{run_prefix}_wrong_customer",
    ]
    with psycopg.connect(resolved_dsn) as conn:
        for run_id in demo_ids:
            conn.execute("DELETE FROM relay_meta.runs WHERE run_id = %s", (run_id,))
        conn.commit()

    backend = PostgresCommerceBackend(dsn=resolved_dsn, drop_on_close=True)
    run_ids = generate_reference_demo(store=store, backend=backend, run_prefix=run_prefix)
    runner = RelayRunner(backend=backend, store=store)
    return store, runner, run_ids
