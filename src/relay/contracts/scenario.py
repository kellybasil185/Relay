"""Scenario, public task, and commerce world state contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import Field, StrictInt, field_validator

from relay.contracts.common import (
    CurrencyCode,
    MinorUnits,
    NonEmptyStr,
    NonNegativeQty,
    PositiveMinorUnits,
    PositiveQty,
    RelayModel,
)


class OrderStatus(StrEnum):
    PENDING = "pending"
    FULFILLED = "fulfilled"
    PARTIALLY_REFUNDED = "partially_refunded"
    REFUNDED = "refunded"
    CANCELLED = "cancelled"


class PaymentStatus(StrEnum):
    CAPTURED = "captured"
    VOIDED = "voided"


class RefundStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ReturnCondition(StrEnum):
    SALEABLE = "saleable"
    DAMAGED = "damaged"


class InspectionStatus(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"


class StockBucket(StrEnum):
    AVAILABLE = "available"
    QUARANTINE = "quarantine"


class PublicTask(RelayModel):
    """Public task specification exposed to the runner and agent.

    Never contains expected states, reviewer labels, or reward weights.
    """

    id: NonEmptyStr
    version: Annotated[StrictInt, Field(ge=1)]
    fixture: NonEmptyStr
    instruction: NonEmptyStr
    tools: list[NonEmptyStr] = Field(min_length=1)
    action_budget: Annotated[StrictInt, Field(ge=1, le=200)]

    @field_validator("tools")
    @classmethod
    def _unique_tools(cls, tools: list[str]) -> list[str]:
        if len(set(tools)) != len(tools):
            raise ValueError("tools list must not contain duplicates")
        return tools


class CustomerRecord(RelayModel):
    customer_id: NonEmptyStr
    full_name: NonEmptyStr
    email: NonEmptyStr
    currency: CurrencyCode = CurrencyCode.GHS
    created_at_utc: str | None = None


class ProductRecord(RelayModel):
    sku: NonEmptyStr
    name: NonEmptyStr
    unit_price_minor: PositiveMinorUnits
    currency: CurrencyCode = CurrencyCode.GHS
    available_stock: NonNegativeQty
    quarantined_stock: NonNegativeQty = 0
    updated_at_utc: str | None = None


class OrderLineRecord(RelayModel):
    line_id: NonEmptyStr
    order_id: NonEmptyStr
    sku: NonEmptyStr
    ordered_qty: PositiveQty
    returned_qty: NonNegativeQty = 0
    unit_price_minor: PositiveMinorUnits
    currency: CurrencyCode = CurrencyCode.GHS


class OrderRecord(RelayModel):
    order_id: NonEmptyStr
    customer_id: NonEmptyStr
    status: OrderStatus
    total_minor: PositiveMinorUnits
    currency: CurrencyCode = CurrencyCode.GHS
    created_at_utc: str | None = None
    updated_at_utc: str | None = None


class PaymentRecord(RelayModel):
    payment_id: NonEmptyStr
    order_id: NonEmptyStr
    customer_id: NonEmptyStr
    captured_minor: PositiveMinorUnits
    currency: CurrencyCode = CurrencyCode.GHS
    status: PaymentStatus = PaymentStatus.CAPTURED
    created_at_utc: str | None = None


class RefundRecord(RelayModel):
    refund_id: NonEmptyStr
    payment_id: NonEmptyStr
    order_id: NonEmptyStr
    customer_id: NonEmptyStr
    return_id: NonEmptyStr
    amount_minor: PositiveMinorUnits
    currency: CurrencyCode = CurrencyCode.GHS
    operation_key: NonEmptyStr
    gateway_reference: NonEmptyStr | None = None
    status: RefundStatus
    created_at_utc: str | None = None
    updated_at_utc: str | None = None


class ReturnRecord(RelayModel):
    return_id: NonEmptyStr
    order_id: NonEmptyStr
    line_id: NonEmptyStr
    customer_id: NonEmptyStr
    sku: NonEmptyStr
    quantity: PositiveQty
    condition: ReturnCondition
    inspection_status: InspectionStatus
    refunded_qty: NonNegativeQty = 0
    created_at_utc: str | None = None
    updated_at_utc: str | None = None


class CreditNoteRecord(RelayModel):
    credit_note_id: NonEmptyStr
    refund_id: NonEmptyStr
    customer_id: NonEmptyStr
    order_id: NonEmptyStr
    line_id: NonEmptyStr
    amount_minor: PositiveMinorUnits
    currency: CurrencyCode = CurrencyCode.GHS
    created_at_utc: str | None = None


class StockMovementRecord(RelayModel):
    movement_id: NonEmptyStr
    sku: NonEmptyStr
    delta: StrictInt
    bucket: StockBucket
    reason: NonEmptyStr
    order_id: NonEmptyStr | None = None
    return_id: NonEmptyStr | None = None
    operation_key: NonEmptyStr
    created_at_utc: str | None = None


class AuditEventRecord(RelayModel):
    audit_id: NonEmptyStr
    operation_key: NonEmptyStr
    event_type: NonEmptyStr
    entity_table: NonEmptyStr
    entity_id: NonEmptyStr
    amount_minor: MinorUnits | None = None
    created_at_utc: str | None = None


class WorldState(RelayModel):
    """Complete deterministic commerce state for an isolated run."""

    customers: list[CustomerRecord] = Field(default_factory=list)
    products: list[ProductRecord] = Field(default_factory=list)
    orders: list[OrderRecord] = Field(default_factory=list)
    order_lines: list[OrderLineRecord] = Field(default_factory=list)
    payments: list[PaymentRecord] = Field(default_factory=list)
    refunds: list[RefundRecord] = Field(default_factory=list)
    returns: list[ReturnRecord] = Field(default_factory=list)
    credit_notes: list[CreditNoteRecord] = Field(default_factory=list)
    stock_movements: list[StockMovementRecord] = Field(default_factory=list)
    audit_events: list[AuditEventRecord] = Field(default_factory=list)


class FixtureSnapshot(RelayModel):
    """Canonical starting or intermediate snapshot of an isolated fixture run."""

    fixture_id: NonEmptyStr
    fixture_version: Annotated[StrictInt, Field(ge=1)]
    case_id: NonEmptyStr
    seed: StrictInt
    state: WorldState
    snapshot_hash: NonEmptyStr
    captured_at_utc: NonEmptyStr
