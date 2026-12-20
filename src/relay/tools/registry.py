"""Tool registry, strict schema validation, and agent permission checks."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from relay.contracts.action import (
    ActionRequest,
    FinishArgs,
    GetCreditNoteArgs,
    GetOrderArgs,
    GetReturnArgs,
    IssueRefundArgs,
    ValidatedAction,
)
from relay.contracts.common import RelayModel


class ToolError(ValueError):
    """Base error for invalid or unauthorized tool calls."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class UnknownToolError(ToolError):
    """Raised when an agent attempts to call a tool that is not registered."""

    def __init__(self, tool_name: str) -> None:
        super().__init__("unknown_tool", f"Tool '{tool_name}' is not registered.")


class ToolPermissionError(ToolError):
    """Raised when an agent calls a registered tool outside its task permissions."""

    def __init__(self, tool_name: str, allowed_tools: Sequence[str]) -> None:
        allowed = ", ".join(sorted(allowed_tools))
        super().__init__(
            "tool_not_permitted",
            f"Tool '{tool_name}' is not permitted for this task. Allowed tools: [{allowed}].",
        )


class ToolValidationError(ToolError):
    """Raised when tool arguments fail strict contract schema validation."""

    def __init__(self, tool_name: str, detail: str) -> None:
        super().__init__(
            "invalid_arguments",
            f"Arguments for tool '{tool_name}' failed schema validation: {detail}",
        )


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """Published specification of an agent-accessible tool."""

    name: str
    version: str
    description: str
    args_model: type[RelayModel]
    mutates_state: bool
    always_allowed: bool = False

    def json_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "mutates_state": self.mutates_state,
            "parameters": self.args_model.model_json_schema(),
        }


class ToolRegistry:
    """Authoritative registry governing tool visibility, permissions, and validation."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"Tool '{spec.name}' is already registered.")
        self._tools[spec.name] = spec

    def get(self, tool_name: str) -> ToolSpec:
        spec = self._tools.get(tool_name)
        if spec is None:
            raise UnknownToolError(tool_name)
        return spec

    def list_tools(self) -> list[ToolSpec]:
        return [self._tools[name] for name in sorted(self._tools)]

    def validate_task_tools(self, task_tools: Sequence[str]) -> None:
        """Ensure every tool listed in a PublicTask exists in the registry."""
        for tool_name in task_tools:
            self.get(tool_name)

    def validate_action(
        self,
        action: ActionRequest | dict[str, Any],
        *,
        allowed_tools: Sequence[str],
    ) -> ValidatedAction:
        """Validate tool existence, task permission, and strict argument schema."""
        try:
            request = (
                action
                if isinstance(action, ActionRequest)
                else ActionRequest.model_validate(action)
            )
        except ValidationError as exc:
            raise ToolValidationError("<action>", str(exc)) from exc

        spec = self.get(request.tool)

        if not spec.always_allowed and spec.name not in set(allowed_tools):
            raise ToolPermissionError(spec.name, allowed_tools)

        try:
            parsed = spec.args_model.model_validate(request.arguments)
        except ValidationError as exc:
            raise ToolValidationError(spec.name, str(exc)) from exc

        return ValidatedAction(
            tool=spec.name,
            tool_version=spec.version,
            arguments=parsed.model_dump(mode="json"),
        )

    def export_schemas(self, allowed_tools: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """Export published JSON schemas for all tools or a task's permitted subset."""
        allowed_set = set(allowed_tools) if allowed_tools is not None else None
        specs = [
            spec
            for spec in self.list_tools()
            if allowed_set is None or spec.always_allowed or spec.name in allowed_set
        ]
        return [spec.json_schema() for spec in specs]

    def schema_version_hash(self, allowed_tools: Sequence[str] | None = None) -> str:
        """Deterministic short hash of published tool schemas for run manifests."""
        schemas = self.export_schemas(allowed_tools=allowed_tools)
        canonical = json.dumps(schemas, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return f"tools-{hashlib.sha256(canonical).hexdigest()[:16]}"


def default_tool_registry() -> ToolRegistry:
    """Create the standard Relay commerce tool registry."""
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="get_order",
            version="1.0.0",
            description="Fetch an order, its lines, payment summary, and refunds by order_id.",
            args_model=GetOrderArgs,
            mutates_state=False,
        )
    )
    registry.register(
        ToolSpec(
            name="get_return",
            version="1.0.0",
            description="Fetch return inspection details by return_id or order_id.",
            args_model=GetReturnArgs,
            mutates_state=False,
        )
    )
    registry.register(
        ToolSpec(
            name="issue_refund",
            version="1.0.0",
            description=(
                "Issue an idempotent refund in integer minor units for an inspected return "
                "using a required operation_key."
            ),
            args_model=IssueRefundArgs,
            mutates_state=True,
        )
    )
    registry.register(
        ToolSpec(
            name="get_credit_note",
            version="1.0.0",
            description="Fetch credit note details by credit_note_id, order_id, or refund_id.",
            args_model=GetCreditNoteArgs,
            mutates_state=False,
        )
    )
    registry.register(
        ToolSpec(
            name="finish",
            version="1.0.0",
            description="Submit the final response and end the task.",
            args_model=FinishArgs,
            mutates_state=False,
            always_allowed=True,
        )
    )
    return registry
