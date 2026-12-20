"""Evidence store for runs, immutable events, snapshots, verdicts, rewards, and reviews.

Stored outside the resettable commerce world (in `relay_meta` schema for PostgreSQL,
or in memory for unit/stub tests).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from relay.contracts.event import RunEvent, RunManifest
from relay.contracts.observation import TerminationReason
from relay.contracts.scenario import WorldState
from relay.contracts.verdict import ReviewerDecision, RewardRecord, VerdictRecord


@dataclass(frozen=True, slots=True)
class StoredRun:
    """Full stored run bundle retrieved from the evidence store."""

    manifest: RunManifest
    starting_state: WorldState
    final_state: WorldState | None
    final_snapshot_hash: str | None
    gateway_faults: dict[str, list[str]] = field(default_factory=dict)


class EvidenceStore(Protocol):
    """Protocol for persisting and retrieving evaluation evidence outside world state."""

    def save_run_start(
        self,
        manifest: RunManifest,
        starting_state: WorldState,
        *,
        gateway_faults: dict[str, list[str]] | None = None,
    ) -> None: ...

    def append_event(self, event: RunEvent) -> None: ...

    def finish_run(
        self,
        run_id: str,
        *,
        termination_reason: TerminationReason,
        final_response: str | None,
        final_state: WorldState | None,
        final_snapshot_hash: str | None,
        usage: dict[str, Any] | None = None,
    ) -> None: ...

    def get_run(self, run_id: str) -> StoredRun: ...

    def list_runs(
        self,
        *,
        case_id: str | None = None,
        agent_id: str | None = None,
    ) -> list[StoredRun]: ...

    def get_events(self, run_id: str) -> list[RunEvent]: ...

    def save_verdict(self, verdict: VerdictRecord) -> str: ...

    def get_verdicts(self, run_id: str) -> list[VerdictRecord]: ...

    def save_reward(self, reward: RewardRecord) -> str: ...

    def get_rewards(self, run_id: str) -> list[RewardRecord]: ...

    def save_reviewer_decision(self, decision: ReviewerDecision) -> None: ...

    def get_reviewer_decisions(self, run_id: str) -> list[ReviewerDecision]: ...


class InMemoryEvidenceStore:
    """In-memory EvidenceStore for fast stub runner and unit tests."""

    def __init__(self) -> None:
        self._runs: dict[str, StoredRun] = {}
        self._events: dict[str, list[RunEvent]] = {}
        self._verdicts: dict[str, list[VerdictRecord]] = {}
        self._rewards: dict[str, list[RewardRecord]] = {}
        self._decisions: dict[str, list[ReviewerDecision]] = {}

    def save_run_start(
        self,
        manifest: RunManifest,
        starting_state: WorldState,
        *,
        gateway_faults: dict[str, list[str]] | None = None,
    ) -> None:
        if manifest.run_id in self._runs:
            raise ValueError(f"Run '{manifest.run_id}' already exists.")
        self._runs[manifest.run_id] = StoredRun(
            manifest=manifest,
            starting_state=starting_state,
            final_state=None,
            final_snapshot_hash=None,
            gateway_faults={k: list(v) for k, v in (gateway_faults or {}).items()},
        )
        self._events[manifest.run_id] = []

    def append_event(self, event: RunEvent) -> None:
        events = self._events.get(event.run_id)
        if events is None:
            raise KeyError(f"Run '{event.run_id}' not found.")
        if any(existing.ordinal == event.ordinal for existing in events):
            raise ValueError(
                f"Duplicate event ordinal {event.ordinal} for run '{event.run_id}'."
            )
        events.append(event)

    def finish_run(
        self,
        run_id: str,
        *,
        termination_reason: TerminationReason,
        final_response: str | None,
        final_state: WorldState | None,
        final_snapshot_hash: str | None,
        usage: dict[str, Any] | None = None,
    ) -> None:
        stored = self._runs[run_id]
        updated_manifest = stored.manifest.model_copy(
            update={
                "termination_reason": termination_reason,
                "final_response": final_response,
                "usage": usage if usage is not None else stored.manifest.usage,
            }
        )
        self._runs[run_id] = StoredRun(
            manifest=updated_manifest,
            starting_state=stored.starting_state,
            final_state=final_state,
            final_snapshot_hash=final_snapshot_hash,
            gateway_faults=stored.gateway_faults,
        )

    def get_run(self, run_id: str) -> StoredRun:
        if run_id not in self._runs:
            raise KeyError(f"Run '{run_id}' not found.")
        return self._runs[run_id]

    def list_runs(
        self,
        *,
        case_id: str | None = None,
        agent_id: str | None = None,
    ) -> list[StoredRun]:
        runs = list(self._runs.values())
        if case_id is not None:
            runs = [r for r in runs if r.manifest.case_id == case_id]
        if agent_id is not None:
            runs = [r for r in runs if r.manifest.agent_id == agent_id]
        return sorted(runs, key=lambda r: r.manifest.created_at_utc, reverse=True)

    def get_events(self, run_id: str) -> list[RunEvent]:
        if run_id not in self._events:
            raise KeyError(f"Run '{run_id}' not found.")
        return sorted(self._events[run_id], key=lambda ev: ev.ordinal)

    def replace_event_for_test(self, run_id: str, ordinal: int, new_event: RunEvent) -> None:
        """Test helper only: tamper with a stored event to verify replay divergence detection."""
        events = self._events[run_id]
        for idx, existing in enumerate(events):
            if existing.ordinal == ordinal:
                events[idx] = new_event
                return
        raise KeyError(f"Ordinal {ordinal} not found for run '{run_id}'.")

    def save_verdict(self, verdict: VerdictRecord) -> str:
        verdict_id = _hash_id(
            "VRD", f"{verdict.run_id}:{verdict.grader_version}:{verdict.created_at_utc}"
        )
        self._verdicts.setdefault(verdict.run_id, []).append(verdict)
        return verdict_id

    def get_verdicts(self, run_id: str) -> list[VerdictRecord]:
        return list(self._verdicts.get(run_id, []))

    def save_reward(self, reward: RewardRecord) -> str:
        reward_id = _hash_id(
            "RWD",
            f"{reward.run_id}:{reward.policy_name}:{reward.policy_version}:{reward.created_at_utc}",
        )
        self._rewards.setdefault(reward.run_id, []).append(reward)
        return reward_id

    def get_rewards(self, run_id: str) -> list[RewardRecord]:
        return list(self._rewards.get(run_id, []))

    def save_reviewer_decision(self, decision: ReviewerDecision) -> None:
        self._decisions.setdefault(decision.run_id, []).append(decision)

    def get_reviewer_decisions(self, run_id: str) -> list[ReviewerDecision]:
        return list(self._decisions.get(run_id, []))


class PostgresEvidenceStore:
    """PostgreSQL EvidenceStore backed by the dedicated `relay_meta` schema."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def ensure_schema(self) -> None:
        migration_path = (
            Path(__file__).resolve().parent / "migrations" / "002_evaluation_store.sql"
        )
        ddl = migration_path.read_text(encoding="utf-8")
        with psycopg.connect(self._dsn) as conn:
            conn.execute(ddl)
            conn.commit()

    def save_run_start(
        self,
        manifest: RunManifest,
        starting_state: WorldState,
        *,
        gateway_faults: dict[str, list[str]] | None = None,
    ) -> None:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            conn.execute(
                """
                INSERT INTO relay_meta.runs (
                    run_id, case_id, case_version, fixture_id, fixture_version, seed,
                    starting_snapshot_hash, final_snapshot_hash, tool_schema_version,
                    agent_id, model_id, sampling_settings, usage_json, gateway_faults,
                    termination_reason, final_response, starting_state_json,
                    final_state_json, created_at_utc
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s,
                    %s, NULL, %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    NULL, %s
                )
                """,
                (
                    manifest.run_id,
                    manifest.case_id,
                    manifest.case_version,
                    manifest.fixture_id,
                    manifest.fixture_version,
                    manifest.seed,
                    manifest.starting_snapshot_hash,
                    manifest.tool_schema_version,
                    manifest.agent_id,
                    manifest.model_id,
                    Jsonb(manifest.sampling_settings),
                    Jsonb(manifest.usage),
                    Jsonb(gateway_faults or {}),
                    manifest.termination_reason.value if manifest.termination_reason else None,
                    manifest.final_response,
                    Jsonb(starting_state.model_dump(mode="json")),
                    manifest.created_at_utc,
                ),
            )
            conn.commit()

    def append_event(self, event: RunEvent) -> None:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            conn.execute(
                """
                INSERT INTO relay_meta.run_events (
                    run_id, ordinal, tool, tool_version, validated_arguments,
                    result_json, affected_record_refs, state_digest, timestamp_utc
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    event.run_id,
                    event.ordinal,
                    event.tool,
                    event.tool_version,
                    Jsonb(event.validated_arguments),
                    Jsonb(event.result.model_dump(mode="json")),
                    Jsonb([ref.model_dump(mode="json") for ref in event.affected_record_refs]),
                    event.state_digest,
                    event.timestamp_utc,
                ),
            )
            conn.commit()

    def finish_run(
        self,
        run_id: str,
        *,
        termination_reason: TerminationReason,
        final_response: str | None,
        final_state: WorldState | None,
        final_snapshot_hash: str | None,
        usage: dict[str, Any] | None = None,
    ) -> None:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            if usage is not None:
                conn.execute(
                    """
                    UPDATE relay_meta.runs
                    SET termination_reason = %s,
                        final_response = %s,
                        final_state_json = %s,
                        final_snapshot_hash = %s,
                        usage_json = %s
                    WHERE run_id = %s
                    """,
                    (
                        termination_reason.value,
                        final_response,
                        Jsonb(final_state.model_dump(mode="json")) if final_state else None,
                        final_snapshot_hash,
                        Jsonb(usage),
                        run_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE relay_meta.runs
                    SET termination_reason = %s,
                        final_response = %s,
                        final_state_json = %s,
                        final_snapshot_hash = %s
                    WHERE run_id = %s
                    """,
                    (
                        termination_reason.value,
                        final_response,
                        Jsonb(final_state.model_dump(mode="json")) if final_state else None,
                        final_snapshot_hash,
                        run_id,
                    ),
                )
            conn.commit()

    def get_run(self, run_id: str) -> StoredRun:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT * FROM relay_meta.runs WHERE run_id = %s",
                (run_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Run '{run_id}' not found.")
        return _row_to_stored_run(row)

    def list_runs(
        self,
        *,
        case_id: str | None = None,
        agent_id: str | None = None,
    ) -> list[StoredRun]:
        clauses: list[str] = []
        params: list[Any] = []
        if case_id is not None:
            clauses.append("case_id = %s")
            params.append(case_id)
        if agent_id is not None:
            clauses.append("agent_id = %s")
            params.append(agent_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            rows = conn.execute(
                f"SELECT * FROM relay_meta.runs {where} ORDER BY created_at_utc DESC, run_id DESC",
                tuple(params),
            ).fetchall()
        return [_row_to_stored_run(row) for row in rows]

    def get_events(self, run_id: str) -> list[RunEvent]:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            rows = conn.execute(
                "SELECT * FROM relay_meta.run_events WHERE run_id = %s ORDER BY ordinal ASC",
                (run_id,),
            ).fetchall()
        return [
            RunEvent.model_validate(
                {
                    "run_id": r["run_id"],
                    "ordinal": r["ordinal"],
                    "tool": r["tool"],
                    "tool_version": r["tool_version"],
                    "validated_arguments": r["validated_arguments"],
                    "result": r["result_json"],
                    "affected_record_refs": r["affected_record_refs"],
                    "state_digest": r["state_digest"],
                    "timestamp_utc": r["timestamp_utc"],
                }
            )
            for r in rows
        ]

    def save_verdict(self, verdict: VerdictRecord) -> str:
        verdict_id = _hash_id(
            "VRD",
            f"{verdict.run_id}:{verdict.grader_version}:{verdict.created_at_utc}:{len(verdict.checks)}",
        )
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            conn.execute(
                """
                INSERT INTO relay_meta.verdicts (
                    verdict_id, run_id, grader_version, outcome,
                    diagnostic_score, verdict_json, created_at_utc
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (verdict_id) DO NOTHING
                """,
                (
                    verdict_id,
                    verdict.run_id,
                    verdict.grader_version,
                    verdict.outcome.value,
                    verdict.diagnostic_score,
                    Jsonb(verdict.model_dump(mode="json")),
                    verdict.created_at_utc,
                ),
            )
            conn.commit()
        return verdict_id

    def get_verdicts(self, run_id: str) -> list[VerdictRecord]:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            rows = conn.execute(
                """
                SELECT verdict_json FROM relay_meta.verdicts
                WHERE run_id = %s
                ORDER BY created_at_utc ASC, verdict_id ASC
                """,
                (run_id,),
            ).fetchall()
        return [VerdictRecord.model_validate(r["verdict_json"]) for r in rows]

    def save_reward(self, reward: RewardRecord) -> str:
        reward_id = _hash_id(
            "RWD",
            f"{reward.run_id}:{reward.policy_name}:{reward.policy_version}:{reward.created_at_utc}",
        )
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            conn.execute(
                """
                INSERT INTO relay_meta.rewards (
                    reward_id, run_id, policy_name, policy_version,
                    reward_value, reward_json, created_at_utc
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (reward_id) DO NOTHING
                """,
                (
                    reward_id,
                    reward.run_id,
                    reward.policy_name,
                    reward.policy_version,
                    reward.reward_value,
                    Jsonb(reward.model_dump(mode="json")),
                    reward.created_at_utc,
                ),
            )
            conn.commit()
        return reward_id

    def get_rewards(self, run_id: str) -> list[RewardRecord]:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            rows = conn.execute(
                """
                SELECT reward_json FROM relay_meta.rewards
                WHERE run_id = %s
                ORDER BY created_at_utc ASC, reward_id ASC
                """,
                (run_id,),
            ).fetchall()
        return [RewardRecord.model_validate(r["reward_json"]) for r in rows]

    def save_reviewer_decision(self, decision: ReviewerDecision) -> None:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            conn.execute(
                """
                INSERT INTO relay_meta.reviewer_decisions (
                    decision_id, run_id, reviewer_id, action, previous_verdict,
                    new_verdict, reason, second_reviewer_id, decision_json, created_at_utc
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    decision.decision_id,
                    decision.run_id,
                    decision.reviewer_id,
                    decision.action.value,
                    decision.previous_verdict.value,
                    decision.new_verdict.value,
                    decision.reason,
                    decision.second_reviewer_id,
                    Jsonb(decision.model_dump(mode="json")),
                    decision.created_at_utc,
                ),
            )
            conn.commit()

    def get_reviewer_decisions(self, run_id: str) -> list[ReviewerDecision]:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            rows = conn.execute(
                """
                SELECT decision_json FROM relay_meta.reviewer_decisions
                WHERE run_id = %s
                ORDER BY created_at_utc ASC, decision_id ASC
                """,
                (run_id,),
            ).fetchall()
        return [ReviewerDecision.model_validate(r["decision_json"]) for r in rows]


def _row_to_stored_run(row: dict[str, Any]) -> StoredRun:
    manifest = RunManifest(
        run_id=row["run_id"],
        case_id=row["case_id"],
        case_version=row["case_version"],
        fixture_id=row["fixture_id"],
        fixture_version=row["fixture_version"],
        seed=row["seed"],
        starting_snapshot_hash=row["starting_snapshot_hash"],
        tool_schema_version=row["tool_schema_version"],
        agent_id=row["agent_id"],
        model_id=row["model_id"],
        sampling_settings=dict(row["sampling_settings"] or {}),
        usage=dict(row["usage_json"] or {}),
        termination_reason=(
            TerminationReason(row["termination_reason"]) if row["termination_reason"] else None
        ),
        final_response=row["final_response"],
        created_at_utc=row["created_at_utc"],
    )
    starting_state = WorldState.model_validate(row["starting_state_json"])
    final_state = (
        WorldState.model_validate(row["final_state_json"])
        if row["final_state_json"] is not None
        else None
    )
    return StoredRun(
        manifest=manifest,
        starting_state=starting_state,
        final_state=final_state,
        final_snapshot_hash=row["final_snapshot_hash"],
        gateway_faults=dict(row["gateway_faults"] or {}),
    )


def _hash_id(prefix: str, key: str) -> str:
    return f"{prefix}-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:12].upper()}"
