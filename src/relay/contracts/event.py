"""Immutable event trace and run manifest contracts."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, StrictInt

from relay.contracts.common import NonEmptyStr, RecordRef, RelayModel
from relay.contracts.observation import TerminationReason, ToolResponse


class RunEvent(RelayModel):
    """Single immutable tool execution event recorded in the run log."""

    run_id: NonEmptyStr
    ordinal: Annotated[StrictInt, Field(ge=0)]
    tool: NonEmptyStr
    tool_version: NonEmptyStr
    validated_arguments: dict[str, Any]
    result: ToolResponse
    affected_record_refs: list[RecordRef] = Field(default_factory=list)
    state_digest: NonEmptyStr
    timestamp_utc: NonEmptyStr


class RunManifest(RelayModel):
    """Reproducible metadata captured for every run."""

    run_id: NonEmptyStr
    case_id: NonEmptyStr
    case_version: Annotated[StrictInt, Field(ge=1)]
    fixture_id: NonEmptyStr
    fixture_version: Annotated[StrictInt, Field(ge=1)]
    seed: StrictInt
    starting_snapshot_hash: NonEmptyStr
    tool_schema_version: NonEmptyStr
    agent_id: NonEmptyStr
    model_id: NonEmptyStr | None = None
    sampling_settings: dict[str, Any] = Field(default_factory=dict)
    usage: dict[str, Any] = Field(default_factory=dict)
    termination_reason: TerminationReason | None = None
    final_response: str | None = None
    created_at_utc: NonEmptyStr
