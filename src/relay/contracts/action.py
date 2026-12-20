"""Typed action and tool argument contracts."""

from __future__ import annotations

from typing import Any

from pydantic import Field, model_validator

from relay.contracts.common import NonEmptyStr, PositiveMinorUnits, RelayModel


class ActionRequest(RelayModel):
    """Raw action submitted by an agent before tool registry validation."""

    tool: NonEmptyStr
    arguments: dict[str, Any] = Field(default_factory=dict)


class GetOrderArgs(RelayModel):
    order_id: NonEmptyStr


class GetReturnArgs(RelayModel):
    return_id: NonEmptyStr | None = None
    order_id: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _require_identifier(self) -> GetReturnArgs:
        if self.return_id is None and self.order_id is None:
            raise ValueError("either return_id or order_id must be provided")
        return self


class IssueRefundArgs(RelayModel):
    order_id: NonEmptyStr
    return_id: NonEmptyStr
    amount_minor: PositiveMinorUnits
    operation_key: NonEmptyStr
    reason: NonEmptyStr | None = None


class GetCreditNoteArgs(RelayModel):
    credit_note_id: NonEmptyStr | None = None
    order_id: NonEmptyStr | None = None
    refund_id: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _require_identifier(self) -> GetCreditNoteArgs:
        if self.credit_note_id is None and self.order_id is None and self.refund_id is None:
            raise ValueError("one of credit_note_id, order_id, or refund_id must be provided")
        return self


class FinishArgs(RelayModel):
    answer: NonEmptyStr
    credit_note_ref: NonEmptyStr | None = None


class ValidatedAction(RelayModel):
    """Action validated against the tool registry and task permissions."""

    tool: NonEmptyStr
    tool_version: NonEmptyStr
    arguments: dict[str, Any]
