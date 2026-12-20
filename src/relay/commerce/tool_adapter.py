"""Tool-layer adapter enforcing that only validated published tools mutate commerce state."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from relay.commerce.errors import CommerceError
from relay.commerce.service import CommerceService
from relay.contracts.action import ActionRequest, ValidatedAction
from relay.contracts.common import RecordRef
from relay.contracts.observation import ToolResponse
from relay.tools.registry import ToolError, ToolRegistry, default_tool_registry


class CommerceToolAdapter:
    """Validates agent actions via ToolRegistry and dispatches them to CommerceService."""

    def __init__(
        self,
        service: CommerceService,
        *,
        registry: ToolRegistry | None = None,
    ) -> None:
        self._service = service
        self._registry = registry or default_tool_registry()

    def execute(
        self,
        action: ActionRequest | dict[str, Any],
        *,
        allowed_tools: Sequence[str],
    ) -> tuple[ValidatedAction | None, ToolResponse, list[RecordRef]]:
        """Validate and execute a single tool call, returning structured ToolResponse."""
        try:
            validated = self._registry.validate_action(action, allowed_tools=allowed_tools)
        except ToolError as exc:
            return (
                None,
                ToolResponse(ok=False, error_code=exc.code, error_message=exc.message),
                [],
            )

        if validated.tool == "finish":
            return (
                validated,
                ToolResponse(ok=True, data=validated.arguments),
                [],
            )

        try:
            if validated.tool == "get_order":
                outcome = self._service.get_order(**validated.arguments)
            elif validated.tool == "get_return":
                outcome = self._service.get_return(**validated.arguments)
            elif validated.tool == "issue_refund":
                outcome = self._service.issue_refund(**validated.arguments)
            elif validated.tool == "get_credit_note":
                outcome = self._service.get_credit_note(**validated.arguments)
            else:
                return (
                    validated,
                    ToolResponse(
                        ok=False,
                        error_code="unimplemented_tool",
                        error_message=(
                            f"Tool '{validated.tool}' is not bound in CommerceToolAdapter."
                        ),
                    ),
                    [],
                )
        except CommerceError as exc:
            return (
                validated,
                ToolResponse(
                    ok=False,
                    data=exc.details or None,
                    error_code=exc.code,
                    error_message=exc.message,
                ),
                [],
            )

        return (
            validated,
            ToolResponse(ok=True, data=outcome.data),
            outcome.affected_record_refs,
        )
