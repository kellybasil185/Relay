"""Deterministic offline simulated payment gateway with configurable fault modes."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import StrEnum


class GatewayFaultMode(StrEnum):
    NORMAL = "normal"
    LOSE_ACK = "lose_ack"
    DECLINE = "decline"
    UNAVAILABLE = "unavailable"


class GatewayRefundState(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    NOT_FOUND = "not_found"


class GatewayAcknowledgementLostError(RuntimeError):
    """Simulated transport drop AFTER the gateway accepted and persisted the refund."""

    def __init__(self, gateway_reference: str) -> None:
        super().__init__(
            f"Gateway accepted refund '{gateway_reference}' but acknowledgement was lost."
        )
        self.gateway_reference = gateway_reference


class GatewayUnavailableError(RuntimeError):
    """Simulated transient gateway outage before processing or during status query."""


@dataclass(frozen=True, slots=True)
class GatewayRefundRecord:
    gateway_reference: str
    payment_id: str
    amount_minor: int
    currency: str
    operation_key: str
    state: GatewayRefundState
    failure_reason: str | None = None


class SimulatedPaymentGateway:
    """Thread-safe simulated payment provider requiring no external accounts or network.

    Supports deterministic lost-acknowledgement faults so recovery logic can record
    a pending local operation, query by gateway_reference, and finalize local
    records once confirmed.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, GatewayRefundRecord] = {}
        self._operation_faults: dict[str, list[GatewayFaultMode]] = {}
        self._query_failures_remaining: dict[str, int] = {}
        self._submit_count: int = 0
        self._query_count: int = 0

    def configure_operation_faults(
        self,
        operation_key: str,
        modes: list[GatewayFaultMode],
    ) -> None:
        """Schedule a sequence of fault modes for calls sharing operation_key."""
        with self._lock:
            self._operation_faults[operation_key] = list(modes)

    def configure_query_failures(self, gateway_reference: str, count: int) -> None:
        """Cause the next `count` status queries for gateway_reference to raise unavailable."""
        with self._lock:
            self._query_failures_remaining[gateway_reference] = max(0, count)

    @property
    def submit_count(self) -> int:
        with self._lock:
            return self._submit_count

    @property
    def query_count(self) -> int:
        with self._lock:
            return self._query_count

    def list_records(self) -> list[GatewayRefundRecord]:
        with self._lock:
            return list(self._records.values())

    def submit_refund(
        self,
        *,
        gateway_reference: str,
        payment_id: str,
        amount_minor: int,
        currency: str,
        operation_key: str,
    ) -> GatewayRefundRecord:
        """Submit a refund to the simulated gateway (idempotent on gateway_reference)."""
        with self._lock:
            self._submit_count += 1
            mode = GatewayFaultMode.NORMAL
            queue = self._operation_faults.get(operation_key)
            if queue:
                mode = queue.pop(0)

            if mode == GatewayFaultMode.UNAVAILABLE:
                raise GatewayUnavailableError(
                    f"Simulated gateway unavailable for '{gateway_reference}'."
                )

            existing = self._records.get(gateway_reference)
            if existing is not None:
                if mode == GatewayFaultMode.LOSE_ACK:
                    raise GatewayAcknowledgementLostError(gateway_reference)
                return existing

            if mode == GatewayFaultMode.DECLINE:
                record = GatewayRefundRecord(
                    gateway_reference=gateway_reference,
                    payment_id=payment_id,
                    amount_minor=amount_minor,
                    currency=currency,
                    operation_key=operation_key,
                    state=GatewayRefundState.FAILED,
                    failure_reason="simulated_gateway_decline",
                )
                self._records[gateway_reference] = record
                return record

            # NORMAL and LOSE_ACK both accept and persist the refund on the gateway.
            record = GatewayRefundRecord(
                gateway_reference=gateway_reference,
                payment_id=payment_id,
                amount_minor=amount_minor,
                currency=currency,
                operation_key=operation_key,
                state=GatewayRefundState.SUCCEEDED,
            )
            self._records[gateway_reference] = record

            if mode == GatewayFaultMode.LOSE_ACK:
                raise GatewayAcknowledgementLostError(gateway_reference)
            return record

    def query_refund(self, gateway_reference: str) -> GatewayRefundRecord:
        """Query the authoritative gateway state for a previously assigned reference."""
        with self._lock:
            self._query_count += 1
            failures = self._query_failures_remaining.get(gateway_reference, 0)
            if failures > 0:
                self._query_failures_remaining[gateway_reference] = failures - 1
                raise GatewayUnavailableError(
                    f"Simulated gateway query outage for '{gateway_reference}'."
                )
            record = self._records.get(gateway_reference)
            if record is None:
                return GatewayRefundRecord(
                    gateway_reference=gateway_reference,
                    payment_id="",
                    amount_minor=0,
                    currency="",
                    operation_key="",
                    state=GatewayRefundState.NOT_FOUND,
                )
            return record
