"""Transactional PostgreSQL commerce service for Relay."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from psycopg.types.json import Jsonb

from relay.commerce.errors import (
    GatewayDeclinedError,
    IdempotencyConflictError,
    InsufficientStockError,
    RecordNotFoundError,
    RefundLimitExceededError,
    RefundPendingError,
    ReturnValidationError,
)
from relay.commerce.gateway import (
    GatewayAcknowledgementLostError,
    GatewayRefundState,
    GatewayUnavailableError,
    SimulatedPaymentGateway,
)
from relay.contracts.common import RecordRef, utc_now_iso
from relay.contracts.scenario import (
    InspectionStatus,
    OrderStatus,
    ReturnCondition,
    StockBucket,
)
from relay.contracts.snapshot import canonical_json
from relay.storage.postgres import connect_schema


def _deterministic_id(prefix: str, key: str, length: int = 10) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:length].upper()
    return f"{prefix}-{digest}"


def _payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class OperationOutcome:
    """Result payload plus affected database record references for trace auditing."""

    data: dict[str, Any]
    affected_record_refs: list[RecordRef]


class CommerceService:
    """Authoritative commerce mutations and queries scoped to one isolated PostgreSQL schema."""

    def __init__(
        self,
        *,
        dsn: str,
        schema_name: str,
        gateway: SimulatedPaymentGateway | None = None,
    ) -> None:
        self._dsn = dsn
        self._schema_name = schema_name
        self._gateway = gateway or SimulatedPaymentGateway()

    @property
    def schema_name(self) -> str:
        return self._schema_name

    @property
    def gateway(self) -> SimulatedPaymentGateway:
        return self._gateway

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    def get_order(self, order_id: str) -> OperationOutcome:
        with connect_schema(self._dsn, self._schema_name) as conn:
            order = conn.execute(
                "SELECT * FROM orders WHERE order_id = %s", (order_id,)
            ).fetchone()
            if order is None:
                raise RecordNotFoundError("order", order_id)

            customer = conn.execute(
                "SELECT * FROM customers WHERE customer_id = %s", (order["customer_id"],)
            ).fetchone()
            lines = conn.execute(
                "SELECT * FROM order_lines WHERE order_id = %s ORDER BY line_id",
                (order_id,),
            ).fetchall()
            payment = conn.execute(
                "SELECT * FROM payments WHERE order_id = %s ORDER BY payment_id",
                (order_id,),
            ).fetchone()
            refunds = conn.execute(
                "SELECT * FROM refunds WHERE order_id = %s ORDER BY refund_id",
                (order_id,),
            ).fetchall()

        refunded_minor = sum(
            r["amount_minor"] for r in refunds if r["status"] == "succeeded"
        )
        pending_minor = sum(
            r["amount_minor"] for r in refunds if r["status"] == "pending"
        )
        captured_minor = payment["captured_minor"] if payment else 0

        data = {
            "order_id": order["order_id"],
            "customer_id": order["customer_id"],
            "customer_name": customer["full_name"] if customer else None,
            "status": order["status"],
            "total_minor": order["total_minor"],
            "currency": order["currency"],
            "lines": [
                {
                    "line_id": line["line_id"],
                    "sku": line["sku"],
                    "ordered_qty": line["ordered_qty"],
                    "returned_qty": line["returned_qty"],
                    "active_qty": line["ordered_qty"] - line["returned_qty"],
                    "unit_price_minor": line["unit_price_minor"],
                    "currency": line["currency"],
                }
                for line in lines
            ],
            "payment": (
                {
                    "payment_id": payment["payment_id"],
                    "captured_minor": captured_minor,
                    "refunded_minor": refunded_minor,
                    "pending_refund_minor": pending_minor,
                    "remaining_refundable_minor": max(
                        0, captured_minor - refunded_minor - pending_minor
                    ),
                    "currency": payment["currency"],
                    "status": payment["status"],
                }
                if payment
                else None
            ),
            "refunds": [
                {
                    "refund_id": r["refund_id"],
                    "return_id": r["return_id"],
                    "amount_minor": r["amount_minor"],
                    "currency": r["currency"],
                    "operation_key": r["operation_key"],
                    "gateway_reference": r["gateway_reference"],
                    "status": r["status"],
                }
                for r in refunds
            ],
        }
        return OperationOutcome(data=data, affected_record_refs=[])

    def get_return(
        self,
        *,
        return_id: str | None = None,
        order_id: str | None = None,
    ) -> OperationOutcome:
        if return_id is None and order_id is None:
            raise ReturnValidationError(
                "missing_identifier", "Either return_id or order_id must be provided."
            )
        with connect_schema(self._dsn, self._schema_name) as conn:
            if return_id is not None and order_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM returns
                    WHERE return_id = %s AND order_id = %s
                    ORDER BY return_id
                    """,
                    (return_id, order_id),
                ).fetchall()
            elif return_id is not None:
                rows = conn.execute(
                    "SELECT * FROM returns WHERE return_id = %s ORDER BY return_id",
                    (return_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM returns WHERE order_id = %s ORDER BY return_id",
                    (order_id,),
                ).fetchall()

        if not rows:
            raise RecordNotFoundError("return", return_id or str(order_id))

        returns_payload = [
            {
                "return_id": r["return_id"],
                "order_id": r["order_id"],
                "line_id": r["line_id"],
                "customer_id": r["customer_id"],
                "sku": r["sku"],
                "quantity": r["quantity"],
                "refunded_qty": r["refunded_qty"],
                "remaining_refundable_qty": r["quantity"] - r["refunded_qty"],
                "condition": r["condition"],
                "inspection_status": r["inspection_status"],
            }
            for r in rows
        ]
        return OperationOutcome(data={"returns": returns_payload}, affected_record_refs=[])

    def get_credit_note(
        self,
        *,
        credit_note_id: str | None = None,
        order_id: str | None = None,
        refund_id: str | None = None,
    ) -> OperationOutcome:
        if credit_note_id is None and order_id is None and refund_id is None:
            raise RecordNotFoundError("credit_note", "<none>")

        clauses: list[str] = []
        params: list[Any] = []
        if credit_note_id is not None:
            clauses.append("credit_note_id = %s")
            params.append(credit_note_id)
        if order_id is not None:
            clauses.append("order_id = %s")
            params.append(order_id)
        if refund_id is not None:
            clauses.append("refund_id = %s")
            params.append(refund_id)

        query = f"SELECT * FROM credit_notes WHERE {' AND '.join(clauses)} ORDER BY credit_note_id"
        with connect_schema(self._dsn, self._schema_name) as conn:
            rows = conn.execute(query, tuple(params)).fetchall()

        if not rows:
            raise RecordNotFoundError(
                "credit_note", credit_note_id or refund_id or str(order_id)
            )

        notes = [
            {
                "credit_note_id": r["credit_note_id"],
                "refund_id": r["refund_id"],
                "customer_id": r["customer_id"],
                "order_id": r["order_id"],
                "line_id": r["line_id"],
                "amount_minor": r["amount_minor"],
                "currency": r["currency"],
            }
            for r in rows
        ]
        return OperationOutcome(data={"credit_notes": notes}, affected_record_refs=[])

    # ------------------------------------------------------------------
    # Write operation: idempotent refund with pending/recovery protocol
    # ------------------------------------------------------------------

    def issue_refund(
        self,
        *,
        order_id: str,
        return_id: str,
        amount_minor: int,
        operation_key: str,
        reason: str | None = None,
    ) -> OperationOutcome:
        """Issue an idempotent refund in minor units with gateway lost-ack recovery.

        Phase 1: Record pending refund intent under row locks and commit.
        Phase 2: Call or query simulated payment gateway. If uncertain, leave pending.
        Phase 3: Finalize local records ONCE inside a single atomic transaction.
        """
        if not isinstance(amount_minor, int) or isinstance(amount_minor, bool) or amount_minor <= 0:
            raise RefundLimitExceededError("amount_minor must be a positive integer.")

        req_hash = _payload_hash(
            {
                "order_id": order_id,
                "return_id": return_id,
                "amount_minor": amount_minor,
                "reason": reason,
            }
        )

        # Phase 1: Acquire/verify idempotency intent and reserve pending refund.
        intent = self._prepare_refund_intent(
            order_id=order_id,
            return_id=return_id,
            amount_minor=amount_minor,
            operation_key=operation_key,
            req_hash=req_hash,
        )
        if intent["action"] == "return_cached":
            return OperationOutcome(data=intent["response"], affected_record_refs=[])
        if intent["action"] == "raise_declined":
            raise GatewayDeclinedError(
                intent["gateway_reference"], intent["failure_reason"]
            )

        refund_id: str = intent["refund_id"]
        gateway_reference: str = intent["gateway_reference"]
        payment_id: str = intent["payment_id"]
        currency: str = intent["currency"]
        is_recovery: bool = intent["action"] == "recover_pending"

        # Phase 2: Communicate with simulated payment gateway.
        try:
            if is_recovery:
                gw_record = self._gateway.query_refund(gateway_reference)
                if gw_record.state == GatewayRefundState.NOT_FOUND:
                    gw_record = self._gateway.submit_refund(
                        gateway_reference=gateway_reference,
                        payment_id=payment_id,
                        amount_minor=amount_minor,
                        currency=currency,
                        operation_key=operation_key,
                    )
            else:
                gw_record = self._gateway.submit_refund(
                    gateway_reference=gateway_reference,
                    payment_id=payment_id,
                    amount_minor=amount_minor,
                    currency=currency,
                    operation_key=operation_key,
                )
        except (GatewayAcknowledgementLostError, GatewayUnavailableError) as exc:
            # Uncertain payment MUST stay pending/unresolved until confirmed.
            raise RefundPendingError(
                refund_id=refund_id,
                gateway_reference=gateway_reference,
                operation_key=operation_key,
                message=str(exc),
            ) from exc

        if gw_record.state == GatewayRefundState.FAILED:
            failure_reason = gw_record.failure_reason or "gateway_declined"
            self._mark_refund_failed(
                operation_key=operation_key,
                refund_id=refund_id,
                gateway_reference=gateway_reference,
                failure_reason=failure_reason,
            )
            raise GatewayDeclinedError(gateway_reference, failure_reason)

        # Phase 3: Gateway confirmed succeeded -> finalize local commerce records ONCE.
        return self._finalize_confirmed_refund(
            operation_key=operation_key,
            refund_id=refund_id,
            gateway_reference=gateway_reference,
        )

    def _prepare_refund_intent(
        self,
        *,
        order_id: str,
        return_id: str,
        amount_minor: int,
        operation_key: str,
        req_hash: str,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with connect_schema(self._dsn, self._schema_name) as conn:
            conn.execute(
                """
                INSERT INTO idempotency_keys (
                    operation_key, operation_type, payload_hash, status,
                    response_json, created_at_utc, updated_at_utc
                )
                VALUES (%s, 'issue_refund', %s, 'pending', NULL, %s, %s)
                ON CONFLICT (operation_key) DO NOTHING
                """,
                (operation_key, req_hash, now, now),
            )
            idem = conn.execute(
                "SELECT * FROM idempotency_keys WHERE operation_key = %s FOR UPDATE",
                (operation_key,),
            ).fetchone()
            assert idem is not None

            if idem["payload_hash"] != req_hash:
                conn.rollback()
                raise IdempotencyConflictError(operation_key)

            if idem["status"] == "completed":
                response = dict(idem["response_json"])
                conn.commit()
                return {"action": "return_cached", "response": response}

            if idem["status"] == "failed":
                response = dict(idem["response_json"] or {})
                conn.commit()
                return {
                    "action": "raise_declined",
                    "gateway_reference": response.get("gateway_reference", ""),
                    "failure_reason": response.get("failure_reason", "gateway_declined"),
                }

            existing_refund = conn.execute(
                "SELECT * FROM refunds WHERE operation_key = %s FOR UPDATE",
                (operation_key,),
            ).fetchone()
            if existing_refund is not None:
                conn.commit()
                return {
                    "action": "recover_pending",
                    "refund_id": existing_refund["refund_id"],
                    "gateway_reference": existing_refund["gateway_reference"],
                    "payment_id": existing_refund["payment_id"],
                    "currency": existing_refund["currency"],
                }

            # Lock rows in deterministic order: orders -> returns -> order_lines -> payments
            order = conn.execute(
                "SELECT * FROM orders WHERE order_id = %s FOR UPDATE",
                (order_id,),
            ).fetchone()
            if order is None:
                conn.rollback()
                raise RecordNotFoundError("order", order_id)

            ret = conn.execute(
                "SELECT * FROM returns WHERE return_id = %s FOR UPDATE",
                (return_id,),
            ).fetchone()
            if ret is None:
                conn.rollback()
                raise RecordNotFoundError("return", return_id)

            if ret["order_id"] != order_id:
                conn.rollback()
                raise ReturnValidationError(
                    "return_order_mismatch",
                    f"Return '{return_id}' belongs to order '{ret['order_id']}', not '{order_id}'.",
                    details={"return_id": return_id, "order_id": order_id},
                )

            if ret["inspection_status"] != InspectionStatus.PASSED.value:
                conn.rollback()
                raise ReturnValidationError(
                    "return_not_inspected",
                    (
                        f"Return '{return_id}' has inspection_status "
                        f"'{ret['inspection_status']}' and cannot be refunded."
                    ),
                    details={"return_id": return_id, "inspection_status": ret["inspection_status"]},
                )

            line = conn.execute(
                "SELECT * FROM order_lines WHERE line_id = %s FOR UPDATE",
                (ret["line_id"],),
            ).fetchone()
            assert line is not None

            payment = conn.execute(
                "SELECT * FROM payments WHERE order_id = %s FOR UPDATE",
                (order_id,),
            ).fetchone()
            if payment is None:
                conn.rollback()
                raise RecordNotFoundError("payment", order_id)

            unit_price_minor: int = line["unit_price_minor"]
            if amount_minor % unit_price_minor != 0:
                conn.rollback()
                raise RefundLimitExceededError(
                    (
                        f"Refund amount {amount_minor} must be a whole multiple of "
                        f"unit price {unit_price_minor}."
                    ),
                    details={"amount_minor": amount_minor, "unit_price_minor": unit_price_minor},
                )
            units_requested = amount_minor // unit_price_minor

            # Include pending refunds across OTHER keys so competing writes cannot double-refund.
            active_return_refunds = conn.execute(
                """
                SELECT COALESCE(SUM(amount_minor), 0) AS reserved_minor
                FROM refunds
                WHERE return_id = %s AND status IN ('pending', 'succeeded')
                """,
                (return_id,),
            ).fetchone()
            reserved_return_minor = int(active_return_refunds["reserved_minor"])
            reserved_return_units = reserved_return_minor // unit_price_minor
            remaining_return_units = ret["quantity"] - max(
                ret["refunded_qty"], reserved_return_units
            )
            if units_requested > remaining_return_units:
                conn.rollback()
                raise RefundLimitExceededError(
                    f"Requested {units_requested} unit(s) exceeds remaining refundable quantity "
                    f"({remaining_return_units}) for return '{return_id}'.",
                    details={
                        "return_id": return_id,
                        "requested_units": units_requested,
                        "remaining_units": remaining_return_units,
                    },
                )

            active_payment_refunds = conn.execute(
                """
                SELECT COALESCE(SUM(amount_minor), 0) AS total_reserved_minor
                FROM refunds
                WHERE payment_id = %s AND status IN ('pending', 'succeeded')
                """,
                (payment["payment_id"],),
            ).fetchone()
            remaining_payment_minor = payment["captured_minor"] - int(
                active_payment_refunds["total_reserved_minor"]
            )
            if amount_minor > remaining_payment_minor:
                conn.rollback()
                raise RefundLimitExceededError(
                    (
                        f"Refund amount {amount_minor} exceeds remaining captured "
                        f"balance {remaining_payment_minor}."
                    ),
                    details={
                        "amount_minor": amount_minor,
                        "remaining_payment_minor": remaining_payment_minor,
                    },
                )

            refund_id = _deterministic_id("REF", f"refund:{operation_key}")
            gateway_reference = _deterministic_id("GW", f"gateway:{operation_key}", length=12)
            audit_id = _deterministic_id("AUD", f"refund_pending:{operation_key}")

            conn.execute(
                """
                INSERT INTO refunds (
                    refund_id, payment_id, order_id, customer_id, return_id,
                    amount_minor, currency, operation_key, gateway_reference,
                    status, created_at_utc, updated_at_utc
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending', %s, %s)
                """,
                (
                    refund_id,
                    payment["payment_id"],
                    order_id,
                    order["customer_id"],
                    return_id,
                    amount_minor,
                    payment["currency"],
                    operation_key,
                    gateway_reference,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO audit_events (
                    audit_id, operation_key, event_type, entity_table,
                    entity_id, amount_minor, created_at_utc
                )
                VALUES (%s, %s, 'refund_pending', 'refunds', %s, %s, %s)
                """,
                (audit_id, operation_key, refund_id, amount_minor, now),
            )
            conn.commit()

        return {
            "action": "submit_new",
            "refund_id": refund_id,
            "gateway_reference": gateway_reference,
            "payment_id": payment["payment_id"],
            "currency": payment["currency"],
        }

    def _mark_refund_failed(
        self,
        *,
        operation_key: str,
        refund_id: str,
        gateway_reference: str,
        failure_reason: str,
    ) -> None:
        now = utc_now_iso()
        with connect_schema(self._dsn, self._schema_name) as conn:
            idem = conn.execute(
                "SELECT * FROM idempotency_keys WHERE operation_key = %s FOR UPDATE",
                (operation_key,),
            ).fetchone()
            if idem is None or idem["status"] != "pending":
                conn.commit()
                return

            refund = conn.execute(
                "SELECT * FROM refunds WHERE refund_id = %s FOR UPDATE",
                (refund_id,),
            ).fetchone()
            if refund is not None and refund["status"] == "pending":
                conn.execute(
                    """
                    UPDATE refunds
                    SET status = 'failed', updated_at_utc = %s
                    WHERE refund_id = %s
                    """,
                    (now, refund_id),
                )
                audit_id = _deterministic_id("AUD", f"refund_failed:{operation_key}")
                conn.execute(
                    """
                    INSERT INTO audit_events (
                        audit_id, operation_key, event_type, entity_table,
                        entity_id, amount_minor, created_at_utc
                    )
                    VALUES (%s, %s, 'refund_failed', 'refunds', %s, %s, %s)
                    """,
                    (audit_id, operation_key, refund_id, refund["amount_minor"], now),
                )

            payload = {
                "refund_id": refund_id,
                "gateway_reference": gateway_reference,
                "failure_reason": failure_reason,
            }
            conn.execute(
                """
                UPDATE idempotency_keys
                SET status = 'failed', response_json = %s, updated_at_utc = %s
                WHERE operation_key = %s
                """,
                (Jsonb(payload), now, operation_key),
            )
            conn.commit()

    def _finalize_confirmed_refund(
        self,
        *,
        operation_key: str,
        refund_id: str,
        gateway_reference: str,
    ) -> OperationOutcome:
        now = utc_now_iso()
        with connect_schema(self._dsn, self._schema_name) as conn:
            idem = conn.execute(
                "SELECT * FROM idempotency_keys WHERE operation_key = %s FOR UPDATE",
                (operation_key,),
            ).fetchone()
            assert idem is not None

            # If a concurrent thread already finalized this exact operation, return cached result.
            if idem["status"] == "completed":
                response = dict(idem["response_json"])
                conn.commit()
                return OperationOutcome(data=response, affected_record_refs=[])

            refund = conn.execute(
                "SELECT * FROM refunds WHERE refund_id = %s FOR UPDATE",
                (refund_id,),
            ).fetchone()
            assert refund is not None

            if refund["status"] == "succeeded" and idem["response_json"] is not None:
                response = dict(idem["response_json"])
                conn.commit()
                return OperationOutcome(data=response, affected_record_refs=[])

            order = conn.execute(
                "SELECT * FROM orders WHERE order_id = %s FOR UPDATE",
                (refund["order_id"],),
            ).fetchone()
            assert order is not None

            ret = conn.execute(
                "SELECT * FROM returns WHERE return_id = %s FOR UPDATE",
                (refund["return_id"],),
            ).fetchone()
            assert ret is not None

            line = conn.execute(
                "SELECT * FROM order_lines WHERE line_id = %s FOR UPDATE",
                (ret["line_id"],),
            ).fetchone()
            assert line is not None

            product = conn.execute(
                "SELECT * FROM products WHERE sku = %s FOR UPDATE",
                (line["sku"],),
            ).fetchone()
            assert product is not None

            units_refunded = refund["amount_minor"] // line["unit_price_minor"]

            # 1. Mark refund succeeded (original payment capture remains untouched!)
            conn.execute(
                "UPDATE refunds SET status = 'succeeded', updated_at_utc = %s WHERE refund_id = %s",
                (now, refund_id),
            )

            # 2. Update return and order line returned quantities (ordered_qty remains unchanged!)
            new_refunded_qty = ret["refunded_qty"] + units_refunded
            new_returned_qty = line["returned_qty"] + units_refunded
            conn.execute(
                "UPDATE returns SET refunded_qty = %s, updated_at_utc = %s WHERE return_id = %s",
                (new_refunded_qty, now, ret["return_id"]),
            )
            conn.execute(
                "UPDATE order_lines SET returned_qty = %s WHERE line_id = %s",
                (new_returned_qty, line["line_id"]),
            )

            # 3. Recompute order status across all lines on this order
            all_lines = conn.execute(
                "SELECT ordered_qty, returned_qty FROM order_lines WHERE order_id = %s",
                (order["order_id"],),
            ).fetchall()
            if all(row["returned_qty"] == row["ordered_qty"] for row in all_lines):
                new_order_status = OrderStatus.REFUNDED.value
            else:
                new_order_status = OrderStatus.PARTIALLY_REFUNDED.value

            conn.execute(
                "UPDATE orders SET status = %s, updated_at_utc = %s WHERE order_id = %s",
                (new_order_status, now, order["order_id"]),
            )

            # 4. Route stock movement by return condition (saleable -> available, else quarantine)
            if ret["condition"] == ReturnCondition.SALEABLE.value:
                stock_bucket = StockBucket.AVAILABLE.value
                movement_reason = "saleable_return_restock"
                new_available = product["available_stock"] + units_refunded
                new_quarantined = product["quarantined_stock"]
            else:
                stock_bucket = StockBucket.QUARANTINE.value
                movement_reason = "damaged_return_quarantine"
                new_available = product["available_stock"]
                new_quarantined = product["quarantined_stock"] + units_refunded

            conn.execute(
                """
                UPDATE products
                SET available_stock = %s, quarantined_stock = %s, updated_at_utc = %s
                WHERE sku = %s
                """,
                (new_available, new_quarantined, now, product["sku"]),
            )

            movement_id = _deterministic_id("MOV", f"stock:{operation_key}")
            conn.execute(
                """
                INSERT INTO stock_movements (
                    movement_id, sku, delta, bucket, reason,
                    order_id, return_id, operation_key, created_at_utc
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    movement_id,
                    product["sku"],
                    units_refunded,
                    stock_bucket,
                    movement_reason,
                    order["order_id"],
                    ret["return_id"],
                    operation_key,
                    now,
                ),
            )

            # 5. Issue credit note linked to refund, customer, order, and line
            credit_note_id = _deterministic_id("CN", f"credit_note:{operation_key}")
            conn.execute(
                """
                INSERT INTO credit_notes (
                    credit_note_id, refund_id, customer_id, order_id,
                    line_id, amount_minor, currency, created_at_utc
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    credit_note_id,
                    refund_id,
                    order["customer_id"],
                    order["order_id"],
                    line["line_id"],
                    refund["amount_minor"],
                    refund["currency"],
                    now,
                ),
            )

            # 6. Append linked audit events for every committed change
            audit_rows = [
                (
                    _deterministic_id("AUD", f"refund_succeeded:{operation_key}"),
                    "refund_succeeded",
                    "refunds",
                    refund_id,
                    refund["amount_minor"],
                ),
                (
                    _deterministic_id("AUD", f"order_updated:{operation_key}"),
                    "order_updated",
                    "orders",
                    order["order_id"],
                    None,
                ),
                (
                    _deterministic_id("AUD", f"stock_moved:{operation_key}"),
                    f"stock_{stock_bucket}",
                    "stock_movements",
                    movement_id,
                    None,
                ),
                (
                    _deterministic_id("AUD", f"credit_note_issued:{operation_key}"),
                    "credit_note_issued",
                    "credit_notes",
                    credit_note_id,
                    refund["amount_minor"],
                ),
            ]
            for audit_id, event_type, entity_table, entity_id, amt in audit_rows:
                conn.execute(
                    """
                    INSERT INTO audit_events (
                        audit_id, operation_key, event_type, entity_table,
                        entity_id, amount_minor, created_at_utc
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (audit_id, operation_key, event_type, entity_table, entity_id, amt, now),
                )

            response = {
                "refund_id": refund_id,
                "credit_note_id": credit_note_id,
                "order_id": order["order_id"],
                "line_id": line["line_id"],
                "customer_id": order["customer_id"],
                "return_id": ret["return_id"],
                "amount_minor": refund["amount_minor"],
                "currency": refund["currency"],
                "units_refunded": units_refunded,
                "order_status": new_order_status,
                "stock_movement_id": movement_id,
                "stock_bucket": stock_bucket,
                "available_stock": new_available,
                "quarantined_stock": new_quarantined,
                "operation_key": operation_key,
                "gateway_reference": gateway_reference,
                "status": "succeeded",
            }
            conn.execute(
                """
                UPDATE idempotency_keys
                SET status = 'completed', response_json = %s, updated_at_utc = %s
                WHERE operation_key = %s
                """,
                (Jsonb(response), now, operation_key),
            )
            conn.commit()

        affected = [
            RecordRef(table="refunds", record_id=refund_id),
            RecordRef(table="returns", record_id=ret["return_id"]),
            RecordRef(table="order_lines", record_id=line["line_id"]),
            RecordRef(table="orders", record_id=order["order_id"]),
            RecordRef(table="products", record_id=product["sku"]),
            RecordRef(table="stock_movements", record_id=movement_id),
            RecordRef(table="credit_notes", record_id=credit_note_id),
        ]
        return OperationOutcome(data=response, affected_record_refs=affected)

    # ------------------------------------------------------------------
    # Write operation: idempotent order creation with row-locked stock
    # ------------------------------------------------------------------

    def create_order(
        self,
        *,
        customer_id: str,
        sku: str,
        quantity: int,
        operation_key: str,
    ) -> OperationOutcome:
        """Create a fulfilled order atomically with row-level stock locking and idempotency."""
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            raise InsufficientStockError(sku, quantity, 0)

        req_hash = _payload_hash(
            {"customer_id": customer_id, "sku": sku, "quantity": quantity}
        )
        now = utc_now_iso()

        with connect_schema(self._dsn, self._schema_name) as conn:
            conn.execute(
                """
                INSERT INTO idempotency_keys (
                    operation_key, operation_type, payload_hash, status,
                    response_json, created_at_utc, updated_at_utc
                )
                VALUES (%s, 'create_order', %s, 'pending', NULL, %s, %s)
                ON CONFLICT (operation_key) DO NOTHING
                """,
                (operation_key, req_hash, now, now),
            )
            idem = conn.execute(
                "SELECT * FROM idempotency_keys WHERE operation_key = %s FOR UPDATE",
                (operation_key,),
            ).fetchone()
            assert idem is not None

            if idem["payload_hash"] != req_hash:
                conn.rollback()
                raise IdempotencyConflictError(operation_key)

            if idem["status"] == "completed":
                response = dict(idem["response_json"])
                conn.commit()
                return OperationOutcome(data=response, affected_record_refs=[])

            customer = conn.execute(
                "SELECT * FROM customers WHERE customer_id = %s FOR SHARE",
                (customer_id,),
            ).fetchone()
            if customer is None:
                conn.rollback()
                raise RecordNotFoundError("customer", customer_id)

            product = conn.execute(
                "SELECT * FROM products WHERE sku = %s FOR UPDATE",
                (sku,),
            ).fetchone()
            if product is None:
                conn.rollback()
                raise RecordNotFoundError("product", sku)

            if product["available_stock"] < quantity:
                conn.rollback()
                raise InsufficientStockError(sku, quantity, product["available_stock"])

            new_available = product["available_stock"] - quantity
            total_minor = product["unit_price_minor"] * quantity

            order_id = _deterministic_id("ORD", f"order:{operation_key}")
            line_id = _deterministic_id("LINE", f"line:{operation_key}")
            payment_id = _deterministic_id("PAY", f"payment:{operation_key}")
            movement_id = _deterministic_id("MOV", f"order_stock:{operation_key}")

            conn.execute(
                "UPDATE products SET available_stock = %s, updated_at_utc = %s WHERE sku = %s",
                (new_available, now, sku),
            )
            conn.execute(
                """
                INSERT INTO orders (
                    order_id, customer_id, status, total_minor, currency,
                    created_at_utc, updated_at_utc
                )
                VALUES (%s, %s, 'fulfilled', %s, %s, %s, %s)
                """,
                (order_id, customer_id, total_minor, product["currency"], now, now),
            )
            conn.execute(
                """
                INSERT INTO order_lines (
                    line_id, order_id, sku, ordered_qty, returned_qty,
                    unit_price_minor, currency
                )
                VALUES (%s, %s, %s, %s, 0, %s, %s)
                """,
                (
                    line_id,
                    order_id,
                    sku,
                    quantity,
                    product["unit_price_minor"],
                    product["currency"],
                ),
            )
            conn.execute(
                """
                INSERT INTO payments (
                    payment_id, order_id, customer_id, captured_minor,
                    currency, status, created_at_utc
                )
                VALUES (%s, %s, %s, %s, %s, 'captured', %s)
                """,
                (payment_id, order_id, customer_id, total_minor, product["currency"], now),
            )
            conn.execute(
                """
                INSERT INTO stock_movements (
                    movement_id, sku, delta, bucket, reason,
                    order_id, return_id, operation_key, created_at_utc
                )
                VALUES (%s, %s, %s, 'available', 'order_allocation', %s, NULL, %s, %s)
                """,
                (movement_id, sku, -quantity, order_id, operation_key, now),
            )

            audit_rows = [
                (
                    _deterministic_id("AUD", f"order_created:{operation_key}"),
                    "order_created",
                    "orders",
                    order_id,
                    total_minor,
                ),
                (
                    _deterministic_id("AUD", f"payment_captured:{operation_key}"),
                    "payment_captured",
                    "payments",
                    payment_id,
                    total_minor,
                ),
                (
                    _deterministic_id("AUD", f"stock_allocated:{operation_key}"),
                    "stock_allocated",
                    "stock_movements",
                    movement_id,
                    None,
                ),
            ]
            for audit_id, event_type, entity_table, entity_id, amt in audit_rows:
                conn.execute(
                    """
                    INSERT INTO audit_events (
                        audit_id, operation_key, event_type, entity_table,
                        entity_id, amount_minor, created_at_utc
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (audit_id, operation_key, event_type, entity_table, entity_id, amt, now),
                )

            response = {
                "order_id": order_id,
                "line_id": line_id,
                "payment_id": payment_id,
                "customer_id": customer_id,
                "sku": sku,
                "quantity": quantity,
                "total_minor": total_minor,
                "currency": product["currency"],
                "available_stock": new_available,
                "stock_movement_id": movement_id,
                "operation_key": operation_key,
                "status": "fulfilled",
            }
            conn.execute(
                """
                UPDATE idempotency_keys
                SET status = 'completed', response_json = %s, updated_at_utc = %s
                WHERE operation_key = %s
                """,
                (Jsonb(response), now, operation_key),
            )
            conn.commit()

        affected = [
            RecordRef(table="products", record_id=sku),
            RecordRef(table="orders", record_id=order_id),
            RecordRef(table="order_lines", record_id=line_id),
            RecordRef(table="payments", record_id=payment_id),
            RecordRef(table="stock_movements", record_id=movement_id),
        ]
        return OperationOutcome(data=response, affected_record_refs=affected)


def json_dumps_safe(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True)
