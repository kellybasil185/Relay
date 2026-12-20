"""Domain errors raised by the Relay commerce service."""

from __future__ import annotations

from typing import Any


class CommerceError(Exception):
    """Base error for domain-level commerce failures."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class RecordNotFoundError(CommerceError):
    def __init__(self, entity: str, identifier: str) -> None:
        super().__init__(
            "record_not_found",
            f"{entity} '{identifier}' was not found.",
            details={"entity": entity, "identifier": identifier},
        )


class IdempotencyConflictError(CommerceError):
    """Raised when an operation_key is reused with a different payload."""

    def __init__(self, operation_key: str) -> None:
        super().__init__(
            "idempotency_conflict",
            f"Operation key '{operation_key}' was already used with a different payload.",
            details={"operation_key": operation_key},
        )


class ReturnValidationError(CommerceError):
    """Raised when a return does not belong to the order or has not passed inspection."""

    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, details=details)


class RefundLimitExceededError(CommerceError):
    """Raised when a refund exceeds remaining return quantity or captured payment balance."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("refund_limit_exceeded", message, details=details)


class InsufficientStockError(CommerceError):
    """Raised when requested stock exceeds available inventory."""

    def __init__(self, sku: str, requested: int, available: int) -> None:
        super().__init__(
            "insufficient_stock",
            (
                f"Insufficient available stock for SKU '{sku}': "
                f"requested {requested}, available {available}."
            ),
            details={"sku": sku, "requested": requested, "available": available},
        )


class RefundPendingError(CommerceError):
    """Raised when a payment gateway outcome is uncertain and remains pending confirmation."""

    def __init__(
        self,
        *,
        refund_id: str,
        gateway_reference: str,
        operation_key: str,
        message: str = "Payment gateway acknowledgement lost; refund remains pending confirmation.",
    ) -> None:
        super().__init__(
            "refund_pending",
            message,
            details={
                "refund_id": refund_id,
                "gateway_reference": gateway_reference,
                "operation_key": operation_key,
            },
        )
        self.refund_id = refund_id
        self.gateway_reference = gateway_reference
        self.operation_key = operation_key


class GatewayDeclinedError(CommerceError):
    """Raised when the simulated payment gateway explicitly declines a refund."""

    def __init__(self, gateway_reference: str, reason: str) -> None:
        super().__init__(
            "gateway_declined",
            f"Payment gateway declined refund '{gateway_reference}': {reason}",
            details={"gateway_reference": gateway_reference, "reason": reason},
        )
