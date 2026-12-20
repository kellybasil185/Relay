"""Observation and step contracts enforcing strict agent/evaluator separation."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any

from pydantic import Field, StrictBool, StrictInt

from relay.contracts.common import NonEmptyStr, RecordRef, RelayModel


class TerminationReason(StrEnum):
    SUBMITTED_ANSWER = "submitted_answer"
    ACTION_BUDGET_EXHAUSTED = "action_budget_exhausted"
    PROVIDER_FAILURE = "provider_failure"
    FIXTURE_ERROR = "fixture_error"
    ENVIRONMENT_ERROR = "environment_error"


class ToolResponse(RelayModel):
    """Structured result returned by executing a tool call."""

    ok: StrictBool
    data: dict[str, Any] | None = None
    error_code: NonEmptyStr | None = None
    error_message: NonEmptyStr | None = None


class AgentObservation(RelayModel):
    """Public observation visible to the agent.

    By contract this never contains expected states, reviewer labels,
    grader diagnostics, or reward internals.
    """

    case_id: NonEmptyStr
    case_version: Annotated[StrictInt, Field(ge=1)]
    instruction: NonEmptyStr
    allowed_tools: list[NonEmptyStr]
    action_budget: Annotated[StrictInt, Field(ge=1)]
    step_ordinal: Annotated[StrictInt, Field(ge=0)]
    steps_remaining: Annotated[StrictInt, Field(ge=0)]
    last_tool: NonEmptyStr | None = None
    last_result: ToolResponse | None = None
    public_context: dict[str, Any] = Field(default_factory=dict)


class StepDiagnostics(RelayModel):
    """Internal diagnostic metadata recorded by the runner and hidden from agents."""

    tool_version: NonEmptyStr
    affected_record_refs: list[RecordRef] = Field(default_factory=list)
    state_digest: NonEmptyStr
    infra_error: NonEmptyStr | None = None


class StepResult(RelayModel):
    """Full step transition returned to the evaluation engine."""

    observation: AgentObservation
    reward: float | None = None
    terminated: StrictBool = False
    truncated: StrictBool = False
    termination_reason: TerminationReason | None = None
    diagnostics: StepDiagnostics
