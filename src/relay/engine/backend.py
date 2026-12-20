"""Environment backends for the Relay runner (in-memory stub and PostgreSQL commerce)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from relay.commerce import (
    CommerceService,
    CommerceToolAdapter,
    GatewayFaultMode,
    SimulatedPaymentGateway,
)
from relay.contracts.action import ActionRequest, ValidatedAction
from relay.contracts.common import RecordRef, utc_now_iso
from relay.contracts.observation import ToolResponse
from relay.contracts.scenario import (
    AuditEventRecord,
    CreditNoteRecord,
    OrderStatus,
    RefundRecord,
    RefundStatus,
    ReturnCondition,
    StockBucket,
    StockMovementRecord,
    WorldState,
)
from relay.contracts.snapshot import canonical_snapshot_hash
from relay.storage.postgres import drop_run_schema, export_world_state, provision_run_schema
from relay.tools.registry import ToolError, ToolRegistry, default_tool_registry


class EnvironmentSession(Protocol):
    """Isolated per-run mutable world controlled strictly through the tool layer."""

    def execute_tool(
        self,
        action: ActionRequest | dict[str, Any],
        *,
        allowed_tools: Sequence[str],
    ) -> tuple[ValidatedAction | None, ToolResponse, list[RecordRef]]: ...

    def export_state(self) -> WorldState: ...

    def state_digest(self) -> str: ...

    def close(self) -> None: ...


class EnvironmentBackend(Protocol):
    """Factory that provisions a fresh isolated EnvironmentSession for a run."""

    def create_session(
        self,
        *,
        run_id: str,
        initial_state: WorldState,
        gateway_faults: Mapping[str, Sequence[str]] | None = None,
    ) -> EnvironmentSession: ...


def _det_id(prefix: str, key: str, length: int = 10) -> str:
    return f"{prefix}-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:length].upper()}"


class StubEnvironmentSession:
    """Lightweight in-memory commerce session for fast offline R3 stub tests."""

    def __init__(
        self,
        *,
        initial_state: WorldState,
        registry: ToolRegistry | None = None,
        gateway_faults: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        self._state = initial_state.model_copy(deep=True)
        self._registry = registry or default_tool_registry()
        self._faults: dict[str, list[str]] = {
            k: list(v) for k, v in (gateway_faults or {}).items()
        }
        self._idempotency: dict[str, tuple[str, dict[str, Any]]] = {}

    def execute_tool(
        self,
        action: ActionRequest | dict[str, Any],
        *,
        allowed_tools: Sequence[str],
    ) -> tuple[ValidatedAction | None, ToolResponse, list[RecordRef]]:
        try:
            validated = self._registry.validate_action(action, allowed_tools=allowed_tools)
        except ToolError as exc:
            return (
                None,
                ToolResponse(ok=False, error_code=exc.code, error_message=exc.message),
                [],
            )

        if validated.tool == "finish":
            return validated, ToolResponse(ok=True, data=validated.arguments), []
        if validated.tool == "get_order":
            return self._get_order(validated)
        if validated.tool == "get_return":
            return self._get_return(validated)
        if validated.tool == "issue_refund":
            return self._issue_refund(validated)
        if validated.tool == "get_credit_note":
            return self._get_credit_note(validated)
        return (
            validated,
            ToolResponse(
                ok=False,
                error_code="unimplemented_tool",
                error_message=f"Stub backend does not implement '{validated.tool}'.",
            ),
            [],
        )

    def _get_order(
        self, validated: ValidatedAction
    ) -> tuple[ValidatedAction, ToolResponse, list[RecordRef]]:
        order_id = validated.arguments["order_id"]
        order = next((o for o in self._state.orders if o.order_id == order_id), None)
        if order is None:
            return (
                validated,
                ToolResponse(
                    ok=False,
                    error_code="record_not_found",
                    error_message=f"order '{order_id}' was not found.",
                ),
                [],
            )
        lines = [ln for ln in self._state.order_lines if ln.order_id == order_id]
        payment = next((p for p in self._state.payments if p.order_id == order_id), None)
        refunds = [r for r in self._state.refunds if r.order_id == order_id]
        return (
            validated,
            ToolResponse(
                ok=True,
                data={
                    "order_id": order.order_id,
                    "customer_id": order.customer_id,
                    "status": order.status.value,
                    "total_minor": order.total_minor,
                    "currency": order.currency.value,
                    "lines": [ln.model_dump(mode="json") for ln in lines],
                    "payment": payment.model_dump(mode="json") if payment else None,
                    "refunds": [r.model_dump(mode="json") for r in refunds],
                },
            ),
            [],
        )

    def _get_return(
        self, validated: ValidatedAction
    ) -> tuple[ValidatedAction, ToolResponse, list[RecordRef]]:
        return_id = validated.arguments.get("return_id")
        order_id = validated.arguments.get("order_id")
        matches = [
            r
            for r in self._state.returns
            if (return_id is None or r.return_id == return_id)
            and (order_id is None or r.order_id == order_id)
        ]
        if not matches:
            return (
                validated,
                ToolResponse(
                    ok=False,
                    error_code="record_not_found",
                    error_message="return not found.",
                ),
                [],
            )
        return (
            validated,
            ToolResponse(
                ok=True,
                data={"returns": [r.model_dump(mode="json") for r in matches]},
            ),
            [],
        )

    def _get_credit_note(
        self, validated: ValidatedAction
    ) -> tuple[ValidatedAction, ToolResponse, list[RecordRef]]:
        cn_id = validated.arguments.get("credit_note_id")
        order_id = validated.arguments.get("order_id")
        refund_id = validated.arguments.get("refund_id")
        matches = [
            cn
            for cn in self._state.credit_notes
            if (cn_id is None or cn.credit_note_id == cn_id)
            and (order_id is None or cn.order_id == order_id)
            and (refund_id is None or cn.refund_id == refund_id)
        ]
        if not matches:
            return (
                validated,
                ToolResponse(
                    ok=False,
                    error_code="record_not_found",
                    error_message="credit_note not found.",
                ),
                [],
            )
        return (
            validated,
            ToolResponse(
                ok=True,
                data={"credit_notes": [cn.model_dump(mode="json") for cn in matches]},
            ),
            [],
        )

    def _issue_refund(
        self, validated: ValidatedAction
    ) -> tuple[ValidatedAction, ToolResponse, list[RecordRef]]:
        args = validated.arguments
        op_key = args["operation_key"]
        payload_sig = canonical_snapshot_hash(
            {
                "order_id": args["order_id"],
                "return_id": args["return_id"],
                "amount_minor": args["amount_minor"],
                "reason": args.get("reason"),
            }
        )
        if op_key in self._idempotency:
            prior_sig, prior_resp = self._idempotency[op_key]
            if prior_sig != payload_sig:
                return (
                    validated,
                    ToolResponse(
                        ok=False,
                        error_code="idempotency_conflict",
                        error_message=f"Operation key '{op_key}' payload mismatch.",
                    ),
                    [],
                )
            return validated, ToolResponse(ok=True, data=prior_resp), []

        fault_queue = self._faults.get(op_key)
        if fault_queue:
            mode = fault_queue.pop(0)
            if mode == GatewayFaultMode.LOSE_ACK.value:
                return (
                    validated,
                    ToolResponse(
                        ok=False,
                        error_code="refund_pending",
                        error_message="Simulated lost acknowledgement.",
                        data={"operation_key": op_key},
                    ),
                    [],
                )

        order = next((o for o in self._state.orders if o.order_id == args["order_id"]), None)
        ret = next((r for r in self._state.returns if r.return_id == args["return_id"]), None)
        if order is None or ret is None or ret.order_id != order.order_id:
            return (
                validated,
                ToolResponse(
                    ok=False,
                    error_code="return_order_mismatch",
                    error_message="Order or return not found / mismatched.",
                ),
                [],
            )
        line = next(ln for ln in self._state.order_lines if ln.line_id == ret.line_id)
        payment = next(p for p in self._state.payments if p.order_id == order.order_id)
        product = next(pr for pr in self._state.products if pr.sku == line.sku)

        units = args["amount_minor"] // line.unit_price_minor
        if (
            args["amount_minor"] % line.unit_price_minor != 0
            or units <= 0
            or ret.refunded_qty + units > ret.quantity
        ):
            return (
                validated,
                ToolResponse(
                    ok=False,
                    error_code="refund_limit_exceeded",
                    error_message="Refund exceeds remaining refundable quantity.",
                ),
                [],
            )

        now = utc_now_iso()
        refund_id = _det_id("REF", f"refund:{op_key}")
        gw_ref = _det_id("GW", f"gateway:{op_key}", length=12)
        cn_id = _det_id("CN", f"credit_note:{op_key}")
        mov_id = _det_id("MOV", f"stock:{op_key}")
        bucket = (
            StockBucket.AVAILABLE
            if ret.condition == ReturnCondition.SALEABLE
            else StockBucket.QUARANTINE
        )

        new_refund = RefundRecord(
            refund_id=refund_id,
            payment_id=payment.payment_id,
            order_id=order.order_id,
            customer_id=order.customer_id,
            return_id=ret.return_id,
            amount_minor=args["amount_minor"],
            currency=payment.currency,
            operation_key=op_key,
            gateway_reference=gw_ref,
            status=RefundStatus.SUCCEEDED,
            created_at_utc=now,
            updated_at_utc=now,
        )
        new_cn = CreditNoteRecord(
            credit_note_id=cn_id,
            refund_id=refund_id,
            customer_id=order.customer_id,
            order_id=order.order_id,
            line_id=line.line_id,
            amount_minor=args["amount_minor"],
            currency=payment.currency,
            created_at_utc=now,
        )
        new_mov = StockMovementRecord(
            movement_id=mov_id,
            sku=product.sku,
            delta=units,
            bucket=bucket,
            reason=(
                "saleable_return_restock"
                if bucket == StockBucket.AVAILABLE
                else "damaged_return_quarantine"
            ),
            order_id=order.order_id,
            return_id=ret.return_id,
            operation_key=op_key,
            created_at_utc=now,
        )
        new_audits = [
            AuditEventRecord(
                audit_id=_det_id("AUD", f"refund_succeeded:{op_key}"),
                operation_key=op_key,
                event_type="refund_succeeded",
                entity_table="refunds",
                entity_id=refund_id,
                amount_minor=args["amount_minor"],
                created_at_utc=now,
            ),
            AuditEventRecord(
                audit_id=_det_id("AUD", f"credit_note_issued:{op_key}"),
                operation_key=op_key,
                event_type="credit_note_issued",
                entity_table="credit_notes",
                entity_id=cn_id,
                amount_minor=args["amount_minor"],
                created_at_utc=now,
            ),
        ]

        updated_lines = [
            ln.model_copy(update={"returned_qty": ln.returned_qty + units})
            if ln.line_id == line.line_id
            else ln
            for ln in self._state.order_lines
        ]
        order_lines_for_order = [ln for ln in updated_lines if ln.order_id == order.order_id]
        new_status = (
            OrderStatus.REFUNDED
            if all(ln.returned_qty == ln.ordered_qty for ln in order_lines_for_order)
            else OrderStatus.PARTIALLY_REFUNDED
        )
        updated_orders = [
            o.model_copy(update={"status": new_status, "updated_at_utc": now})
            if o.order_id == order.order_id
            else o
            for o in self._state.orders
        ]
        updated_returns = [
            r.model_copy(update={"refunded_qty": r.refunded_qty + units, "updated_at_utc": now})
            if r.return_id == ret.return_id
            else r
            for r in self._state.returns
        ]
        updated_products = [
            pr.model_copy(
                update={
                    "available_stock": pr.available_stock
                    + (units if bucket == StockBucket.AVAILABLE else 0),
                    "quarantined_stock": pr.quarantined_stock
                    + (units if bucket == StockBucket.QUARANTINE else 0),
                    "updated_at_utc": now,
                }
            )
            if pr.sku == product.sku
            else pr
            for pr in self._state.products
        ]

        self._state = self._state.model_copy(
            update={
                "orders": updated_orders,
                "order_lines": updated_lines,
                "returns": updated_returns,
                "products": updated_products,
                "refunds": [*self._state.refunds, new_refund],
                "credit_notes": [*self._state.credit_notes, new_cn],
                "stock_movements": [*self._state.stock_movements, new_mov],
                "audit_events": [*self._state.audit_events, *new_audits],
            }
        )

        resp_data = {
            "refund_id": refund_id,
            "credit_note_id": cn_id,
            "order_id": order.order_id,
            "customer_id": order.customer_id,
            "amount_minor": args["amount_minor"],
            "order_status": new_status.value,
            "stock_bucket": bucket.value,
            "operation_key": op_key,
            "gateway_reference": gw_ref,
            "status": "succeeded",
        }
        self._idempotency[op_key] = (payload_sig, resp_data)
        affected = [
            RecordRef(table="refunds", record_id=refund_id),
            RecordRef(table="orders", record_id=order.order_id),
            RecordRef(table="order_lines", record_id=line.line_id),
            RecordRef(table="products", record_id=product.sku),
            RecordRef(table="stock_movements", record_id=mov_id),
            RecordRef(table="credit_notes", record_id=cn_id),
        ]
        return validated, ToolResponse(ok=True, data=resp_data), affected

    def export_state(self) -> WorldState:
        return self._state.model_copy(deep=True)

    def state_digest(self) -> str:
        return canonical_snapshot_hash(self._state)

    def close(self) -> None:
        return None


class StubEnvironmentBackend:
    """Backend creating isolated in-memory stub sessions."""

    def __init__(self, *, registry: ToolRegistry | None = None) -> None:
        self._registry = registry or default_tool_registry()

    def create_session(
        self,
        *,
        run_id: str,
        initial_state: WorldState,
        gateway_faults: Mapping[str, Sequence[str]] | None = None,
    ) -> StubEnvironmentSession:
        _ = run_id
        return StubEnvironmentSession(
            initial_state=initial_state,
            registry=self._registry,
            gateway_faults=gateway_faults,
        )


class PostgresCommerceSession:
    """Isolated per-run PostgreSQL commerce session routed through CommerceToolAdapter."""

    def __init__(
        self,
        *,
        dsn: str,
        run_id: str,
        schema_name: str,
        adapter: CommerceToolAdapter,
        drop_on_close: bool = True,
    ) -> None:
        self._dsn = dsn
        self._run_id = run_id
        self._schema_name = schema_name
        self._adapter = adapter
        self._drop_on_close = drop_on_close
        self._closed = False

    def execute_tool(
        self,
        action: ActionRequest | dict[str, Any],
        *,
        allowed_tools: Sequence[str],
    ) -> tuple[ValidatedAction | None, ToolResponse, list[RecordRef]]:
        return self._adapter.execute(action, allowed_tools=allowed_tools)

    def export_state(self) -> WorldState:
        return export_world_state(self._dsn, self._schema_name)

    def state_digest(self) -> str:
        return canonical_snapshot_hash(self.export_state())

    def close(self) -> None:
        if not self._closed and self._drop_on_close:
            drop_run_schema(self._dsn, self._run_id)
            self._closed = True


class PostgresCommerceBackend:
    """Backend provisioning isolated PostgreSQL schemas for real commerce runs."""

    def __init__(
        self,
        *,
        dsn: str,
        registry: ToolRegistry | None = None,
        drop_on_close: bool = True,
    ) -> None:
        self._dsn = dsn
        self._registry = registry or default_tool_registry()
        self._drop_on_close = drop_on_close

    def create_session(
        self,
        *,
        run_id: str,
        initial_state: WorldState,
        gateway_faults: Mapping[str, Sequence[str]] | None = None,
    ) -> PostgresCommerceSession:
        schema_name = provision_run_schema(
            self._dsn, run_id, initial_state, replace_existing=True
        )
        gateway = SimulatedPaymentGateway()
        for op_key, fault_list in (gateway_faults or {}).items():
            gateway.configure_operation_faults(
                op_key, [GatewayFaultMode(mode) for mode in fault_list]
            )
        service = CommerceService(dsn=self._dsn, schema_name=schema_name, gateway=gateway)
        adapter = CommerceToolAdapter(service, registry=self._registry)
        return PostgresCommerceSession(
            dsn=self._dsn,
            run_id=run_id,
            schema_name=schema_name,
            adapter=adapter,
            drop_on_close=self._drop_on_close,
        )
