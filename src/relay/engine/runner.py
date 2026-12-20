"""Relay execution engine: reset, step, finish, action budget, and deterministic replay."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from relay.contracts.action import ActionRequest
from relay.contracts.common import utc_now_iso
from relay.contracts.event import RunEvent, RunManifest
from relay.contracts.fixtures import FixtureNotFoundError, reset_fixture
from relay.contracts.observation import (
    AgentObservation,
    StepDiagnostics,
    StepResult,
    TerminationReason,
    ToolResponse,
)
from relay.contracts.scenario import WorldState
from relay.contracts.snapshot import canonical_snapshot_hash
from relay.engine.backend import EnvironmentBackend, EnvironmentSession
from relay.storage.evidence_store import EvidenceStore, StoredRun
from relay.tools.registry import ToolRegistry, default_tool_registry


class AgentProviderError(RuntimeError):
    """Infrastructure/provider error separated from agent business failures."""


class AgentProtocol(Protocol):
    agent_id: str
    model_id: str | None
    sampling_settings: dict[str, Any]

    def next_action(self, observation: AgentObservation) -> ActionRequest: ...

    def usage_summary(self) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class ReplayDivergence:
    """First detected difference between recorded and replayed run execution."""

    ordinal: int
    field: str
    recorded_value: Any
    replayed_value: Any
    recorded_digest: str
    replayed_digest: str


@dataclass(frozen=True, slots=True)
class ReplayReport:
    """Structured result of replaying a recorded run from its original seed."""

    run_id: str
    case_id: str
    seed: int
    matched: bool
    starting_snapshot_matched: bool
    steps_replayed: int
    recorded_final_snapshot_hash: str | None
    replayed_final_snapshot_hash: str
    first_divergence: ReplayDivergence | None = None


@dataclass(frozen=True, slots=True)
class RunExecutionResult:
    """Complete execution outcome returned by RelayRunner.run_agent()."""

    run_id: str
    manifest: RunManifest
    events: list[RunEvent]
    starting_state: WorldState
    final_state: WorldState
    final_snapshot_hash: str


@dataclass
class ActiveRun:
    """Live state of an in-progress reset -> step* -> finish session."""

    run_id: str
    manifest: RunManifest
    allowed_tools: list[str]
    action_budget: int
    session: EnvironmentSession
    observation: AgentObservation
    ordinal: int = 0
    terminated: bool = False
    termination_reason: TerminationReason | None = None
    final_response: str | None = None
    events: list[RunEvent] = field(default_factory=list)


class RelayRunner:
    """Deterministic harness managing reset, step, finish, persistence, and replay."""

    def __init__(
        self,
        *,
        backend: EnvironmentBackend,
        store: EvidenceStore,
        registry: ToolRegistry | None = None,
        cases_dir: Path | None = None,
    ) -> None:
        self._backend = backend
        self._store = store
        self._registry = registry or default_tool_registry()
        self._cases_dir = cases_dir

    def reset(
        self,
        case_id: str,
        seed: int = 0,
        *,
        agent_id: str = "manual",
        model_id: str | None = None,
        sampling_settings: dict[str, Any] | None = None,
        gateway_faults: Mapping[str, Sequence[str]] | None = None,
        run_id: str | None = None,
        state_override: WorldState | None = None,
    ) -> ActiveRun:
        """Reset an isolated world for (case_id, seed) and persist starting snapshot."""
        snapshot, observation = reset_fixture(
            case_id,
            seed=seed,
            cases_dir=self._cases_dir,
            tool_registry=self._registry,
        )
        initial_state = state_override if state_override is not None else snapshot.state
        starting_hash = canonical_snapshot_hash(initial_state)

        resolved_run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
        schema_version = self._registry.schema_version_hash(observation.allowed_tools)
        manifest = RunManifest(
            run_id=resolved_run_id,
            case_id=snapshot.case_id,
            case_version=observation.case_version,
            fixture_id=snapshot.fixture_id,
            fixture_version=snapshot.fixture_version,
            seed=seed,
            starting_snapshot_hash=starting_hash,
            tool_schema_version=schema_version,
            agent_id=agent_id,
            model_id=model_id,
            sampling_settings=dict(sampling_settings or {}),
            usage={},
            termination_reason=None,
            final_response=None,
            created_at_utc=utc_now_iso(),
        )
        faults_dict = {k: list(v) for k, v in (gateway_faults or {}).items()}
        session = self._backend.create_session(
            run_id=resolved_run_id,
            initial_state=initial_state,
            gateway_faults=faults_dict,
        )
        self._store.save_run_start(manifest, initial_state, gateway_faults=faults_dict)

        return ActiveRun(
            run_id=resolved_run_id,
            manifest=manifest,
            allowed_tools=list(observation.allowed_tools),
            action_budget=observation.action_budget,
            session=session,
            observation=observation,
        )

    def step(
        self,
        active: ActiveRun,
        action: ActionRequest | dict[str, Any],
    ) -> StepResult:
        """Validate and execute one action, record an immutable RunEvent, and enforce budget."""
        if active.terminated:
            raise RuntimeError(f"Run '{active.run_id}' has already terminated.")

        ordinal = active.ordinal
        infra_error: str | None = None
        try:
            validated, response, affected = active.session.execute_tool(
                action, allowed_tools=active.allowed_tools
            )
            state_digest = active.session.state_digest()
        except Exception as exc:  # noqa: BLE001 — isolate environment failure from agent failure
            infra_error = f"{type(exc).__name__}: {exc}"
            validated = None
            response = ToolResponse(
                ok=False,
                error_code="environment_error",
                error_message=infra_error,
            )
            affected = []
            state_digest = active.manifest.starting_snapshot_hash

        tool_name = (
            validated.tool
            if validated is not None
            else (action.tool if isinstance(action, ActionRequest) else str(action.get("tool", "")))
        )
        tool_version = validated.tool_version if validated is not None else "invalid"
        validated_args = (
            validated.arguments
            if validated is not None
            else (
                dict(action.arguments)
                if isinstance(action, ActionRequest)
                else dict(action.get("arguments", {}))
            )
        )

        event = RunEvent(
            run_id=active.run_id,
            ordinal=ordinal,
            tool=tool_name or "<unknown>",
            tool_version=tool_version,
            validated_arguments=validated_args,
            result=response,
            affected_record_refs=affected,
            state_digest=state_digest,
            timestamp_utc=utc_now_iso(),
        )
        self._store.append_event(event)
        active.events.append(event)
        active.ordinal += 1

        steps_remaining = max(0, active.action_budget - active.ordinal)
        terminated = False
        truncated = False
        reason: TerminationReason | None = None

        if infra_error is not None:
            terminated = True
            reason = TerminationReason.ENVIRONMENT_ERROR
        elif validated is not None and validated.tool == "finish":
            terminated = True
            reason = TerminationReason.SUBMITTED_ANSWER
            active.final_response = str(validated.arguments["answer"])
        elif steps_remaining == 0:
            truncated = True
            terminated = True
            reason = TerminationReason.ACTION_BUDGET_EXHAUSTED

        next_observation = AgentObservation(
            case_id=active.observation.case_id,
            case_version=active.observation.case_version,
            instruction=active.observation.instruction,
            allowed_tools=list(active.allowed_tools),
            action_budget=active.action_budget,
            step_ordinal=active.ordinal,
            steps_remaining=steps_remaining,
            last_tool=event.tool,
            last_result=response,
            public_context=dict(active.observation.public_context),
        )
        active.observation = next_observation

        if terminated and reason is not None:
            self._finalize_active_run(active, reason=reason, usage=None)

        diagnostics = StepDiagnostics(
            tool_version=tool_version,
            affected_record_refs=affected,
            state_digest=state_digest,
            infra_error=infra_error,
        )
        return StepResult(
            observation=next_observation,
            reward=None,
            terminated=terminated,
            truncated=truncated,
            termination_reason=reason,
            diagnostics=diagnostics,
        )

    def run_agent(
        self,
        case_id: str,
        agent: AgentProtocol,
        *,
        seed: int = 0,
        gateway_faults: Mapping[str, Sequence[str]] | None = None,
        run_id: str | None = None,
        state_override: WorldState | None = None,
    ) -> RunExecutionResult:
        """Execute an agent end-to-end from reset through finish/budget/provider failure."""
        try:
            active = self.reset(
                case_id,
                seed=seed,
                agent_id=agent.agent_id,
                model_id=agent.model_id,
                sampling_settings=agent.sampling_settings,
                gateway_faults=gateway_faults,
                run_id=run_id,
                state_override=state_override,
            )
        except FixtureNotFoundError:
            raise

        try:
            while not active.terminated:
                try:
                    action = agent.next_action(active.observation)
                except AgentProviderError as exc:
                    self._finalize_active_run(
                        active,
                        reason=TerminationReason.PROVIDER_FAILURE,
                        usage=agent.usage_summary(),
                        final_response=f"provider_error: {exc}",
                    )
                    break
                self.step(active, action)

            if active.terminated:
                stored = self._store.get_run(active.run_id)
                usage = agent.usage_summary()
                if usage and usage != stored.manifest.usage:
                    self._store.finish_run(
                        active.run_id,
                        termination_reason=active.termination_reason
                        or TerminationReason.SUBMITTED_ANSWER,
                        final_response=active.final_response,
                        final_state=stored.final_state,
                        final_snapshot_hash=stored.final_snapshot_hash,
                        usage=usage,
                    )
        finally:
            active.session.close()

        stored_final = self._store.get_run(active.run_id)
        assert stored_final.final_state is not None
        assert stored_final.final_snapshot_hash is not None
        return RunExecutionResult(
            run_id=active.run_id,
            manifest=stored_final.manifest,
            events=self._store.get_events(active.run_id),
            starting_state=stored_final.starting_state,
            final_state=stored_final.final_state,
            final_snapshot_hash=stored_final.final_snapshot_hash,
        )

    def _finalize_active_run(
        self,
        active: ActiveRun,
        *,
        reason: TerminationReason,
        usage: dict[str, Any] | None,
        final_response: str | None = None,
    ) -> None:
        active.terminated = True
        active.termination_reason = reason
        if final_response is not None:
            active.final_response = final_response
        final_state = active.session.export_state()
        final_hash = canonical_snapshot_hash(final_state)
        self._store.finish_run(
            active.run_id,
            termination_reason=reason,
            final_response=active.final_response,
            final_state=final_state,
            final_snapshot_hash=final_hash,
            usage=usage,
        )

    def replay(self, run_id: str) -> ReplayReport:
        """Restore the original seed, replay recorded actions, and report first divergence."""
        stored: StoredRun = self._store.get_run(run_id)
        events = self._store.get_events(run_id)
        manifest = stored.manifest

        snapshot, observation = reset_fixture(
            manifest.case_id,
            seed=manifest.seed,
            cases_dir=self._cases_dir,
            tool_registry=self._registry,
        )
        # If the run started from a custom state override (e.g., damaged return test),
        # check whether starting hash matches default fixture; replay uses stored starting_state
        # when fixture hash differs only due to deliberate fixture override, while reporting
        # starting_snapshot_matched transparently.
        starting_matched = snapshot.snapshot_hash == manifest.starting_snapshot_hash
        replay_initial = (
            snapshot.state if starting_matched else stored.starting_state
        )

        replay_session_id = f"replay_{run_id}_{uuid.uuid4().hex[:6]}"
        session = self._backend.create_session(
            run_id=replay_session_id,
            initial_state=replay_initial,
            gateway_faults=stored.gateway_faults,
        )

        first_divergence: ReplayDivergence | None = None
        steps_replayed = 0
        try:
            for recorded in events:
                validated, replayed_resp, _ = session.execute_tool(
                    ActionRequest(tool=recorded.tool, arguments=recorded.validated_arguments),
                    allowed_tools=observation.allowed_tools,
                )
                replayed_digest = session.state_digest()
                replayed_version = validated.tool_version if validated is not None else "invalid"
                steps_replayed += 1

                if first_divergence is None:
                    if replayed_version != recorded.tool_version:
                        first_divergence = ReplayDivergence(
                            ordinal=recorded.ordinal,
                            field="tool_version",
                            recorded_value=recorded.tool_version,
                            replayed_value=replayed_version,
                            recorded_digest=recorded.state_digest,
                            replayed_digest=replayed_digest,
                        )
                    elif replayed_resp.ok != recorded.result.ok:
                        first_divergence = ReplayDivergence(
                            ordinal=recorded.ordinal,
                            field="result.ok",
                            recorded_value=recorded.result.ok,
                            replayed_value=replayed_resp.ok,
                            recorded_digest=recorded.state_digest,
                            replayed_digest=replayed_digest,
                        )
                    elif replayed_resp.error_code != recorded.result.error_code:
                        first_divergence = ReplayDivergence(
                            ordinal=recorded.ordinal,
                            field="result.error_code",
                            recorded_value=recorded.result.error_code,
                            replayed_value=replayed_resp.error_code,
                            recorded_digest=recorded.state_digest,
                            replayed_digest=replayed_digest,
                        )
                    elif replayed_digest != recorded.state_digest:
                        first_divergence = ReplayDivergence(
                            ordinal=recorded.ordinal,
                            field="state_digest",
                            recorded_value=recorded.state_digest,
                            replayed_value=replayed_digest,
                            recorded_digest=recorded.state_digest,
                            replayed_digest=replayed_digest,
                        )

            replayed_final_hash = session.state_digest()
        finally:
            session.close()

        if (
            first_divergence is None
            and stored.final_snapshot_hash is not None
            and replayed_final_hash != stored.final_snapshot_hash
        ):
            first_divergence = ReplayDivergence(
                ordinal=len(events),
                field="final_snapshot_hash",
                recorded_value=stored.final_snapshot_hash,
                replayed_value=replayed_final_hash,
                recorded_digest=stored.final_snapshot_hash,
                replayed_digest=replayed_final_hash,
            )

        return ReplayReport(
            run_id=run_id,
            case_id=manifest.case_id,
            seed=manifest.seed,
            matched=(first_divergence is None),
            starting_snapshot_matched=starting_matched,
            steps_replayed=steps_replayed,
            recorded_final_snapshot_hash=stored.final_snapshot_hash,
            replayed_final_snapshot_hash=replayed_final_hash,
            first_divergence=first_divergence,
        )
