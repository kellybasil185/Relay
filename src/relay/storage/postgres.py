"""PostgreSQL per-run schema provisioning, seeding, and snapshot export."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from relay.contracts.common import CurrencyCode, utc_now_iso
from relay.contracts.scenario import (
    AuditEventRecord,
    CreditNoteRecord,
    CustomerRecord,
    InspectionStatus,
    OrderLineRecord,
    OrderRecord,
    OrderStatus,
    PaymentRecord,
    PaymentStatus,
    ProductRecord,
    RefundRecord,
    RefundStatus,
    ReturnCondition,
    ReturnRecord,
    StockBucket,
    StockMovementRecord,
    WorldState,
)

DEFAULT_DATABASE_URL = "postgresql://relay:relay@localhost:5432/relay"
_RUN_SCHEMA_RE = re.compile(r"^[a-z0-9_]+$")


def default_database_url() -> str:
    """Return the configured PostgreSQL DSN."""
    return os.environ.get("RELAY_DATABASE_URL", DEFAULT_DATABASE_URL)


def schema_name_for_run(run_id: str) -> str:
    """Derive a safe, deterministic PostgreSQL schema name for an isolated run."""
    normalized = re.sub(r"[^a-z0-9]+", "_", run_id.lower()).strip("_")
    if not normalized:
        raise ValueError(f"Invalid run_id for schema derivation: {run_id!r}")
    name = f"run_{normalized}"
    if len(name) > 63:
        name = name[:63].rstrip("_")
    if not _RUN_SCHEMA_RE.match(name):
        raise ValueError(f"Derived schema name is invalid: {name!r}")
    return name


def _commerce_migration_sql() -> str:
    migration_path = Path(__file__).resolve().parent / "migrations" / "001_commerce_schema.sql"
    return migration_path.read_text(encoding="utf-8")


@contextmanager
def connect_schema(
    dsn: str,
    schema_name: str,
    *,
    autocommit: bool = False,
) -> Iterator[psycopg.Connection]:
    """Open a psycopg connection pinned to an isolated run schema via search_path."""
    if not _RUN_SCHEMA_RE.match(schema_name):
        raise ValueError(f"Invalid schema name: {schema_name!r}")
    conn = psycopg.connect(dsn, autocommit=autocommit, row_factory=dict_row)
    try:
        conn.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name))
        )
        if not autocommit:
            conn.commit()
        yield conn
    finally:
        conn.close()


def provision_run_schema(
    dsn: str,
    run_id: str,
    world_state: WorldState,
    *,
    replace_existing: bool = False,
) -> str:
    """Create an isolated PostgreSQL schema for a run, migrate it, and seed fixture records."""
    schema_name = schema_name_for_run(run_id)
    ddl = _commerce_migration_sql()
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        if replace_existing:
            conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema_name))
            )
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema_name)))
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name)))
        conn.execute(ddl)
        _seed_world_state(conn, world_state)
        conn.commit()
    return schema_name


def drop_run_schema(dsn: str, run_id: str) -> None:
    """Drop an isolated run schema and all its commerce tables."""
    schema_name = schema_name_for_run(run_id)
    with psycopg.connect(dsn) as conn:
        conn.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema_name))
        )
        conn.commit()


def _seed_world_state(conn: psycopg.Connection, state: WorldState) -> None:
    now = utc_now_iso()
    for customer in state.customers:
        conn.execute(
            """
            INSERT INTO customers (customer_id, full_name, email, currency, created_at_utc)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                customer.customer_id,
                customer.full_name,
                customer.email,
                customer.currency.value,
                customer.created_at_utc or now,
            ),
        )

    for product in state.products:
        conn.execute(
            """
            INSERT INTO products (
                sku, name, unit_price_minor, currency, available_stock,
                quarantined_stock, updated_at_utc
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                product.sku,
                product.name,
                product.unit_price_minor,
                product.currency.value,
                product.available_stock,
                product.quarantined_stock,
                product.updated_at_utc or now,
            ),
        )

    for order in state.orders:
        conn.execute(
            """
            INSERT INTO orders (
                order_id, customer_id, status, total_minor, currency,
                created_at_utc, updated_at_utc
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                order.order_id,
                order.customer_id,
                order.status.value,
                order.total_minor,
                order.currency.value,
                order.created_at_utc or now,
                order.updated_at_utc or now,
            ),
        )

    for line in state.order_lines:
        conn.execute(
            """
            INSERT INTO order_lines (
                line_id, order_id, sku, ordered_qty, returned_qty,
                unit_price_minor, currency
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                line.line_id,
                line.order_id,
                line.sku,
                line.ordered_qty,
                line.returned_qty,
                line.unit_price_minor,
                line.currency.value,
            ),
        )

    for payment in state.payments:
        conn.execute(
            """
            INSERT INTO payments (
                payment_id, order_id, customer_id, captured_minor,
                currency, status, created_at_utc
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                payment.payment_id,
                payment.order_id,
                payment.customer_id,
                payment.captured_minor,
                payment.currency.value,
                payment.status.value,
                payment.created_at_utc or now,
            ),
        )

    for ret in state.returns:
        conn.execute(
            """
            INSERT INTO returns (
                return_id, order_id, line_id, customer_id, sku, quantity,
                condition, inspection_status, refunded_qty,
                created_at_utc, updated_at_utc
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                ret.return_id,
                ret.order_id,
                ret.line_id,
                ret.customer_id,
                ret.sku,
                ret.quantity,
                ret.condition.value,
                ret.inspection_status.value,
                ret.refunded_qty,
                ret.created_at_utc or now,
                ret.updated_at_utc or now,
            ),
        )

    for refund in state.refunds:
        conn.execute(
            """
            INSERT INTO idempotency_keys (
                operation_key, operation_type, payload_hash, status,
                response_json, created_at_utc, updated_at_utc
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (operation_key) DO NOTHING
            """,
            (
                refund.operation_key,
                "issue_refund",
                f"seed:{refund.operation_key}",
                "completed" if refund.status == RefundStatus.SUCCEEDED else refund.status.value,
                None,
                refund.created_at_utc or now,
                refund.updated_at_utc or now,
            ),
        )
        conn.execute(
            """
            INSERT INTO refunds (
                refund_id, payment_id, order_id, customer_id, return_id,
                amount_minor, currency, operation_key, gateway_reference,
                status, created_at_utc, updated_at_utc
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                refund.refund_id,
                refund.payment_id,
                refund.order_id,
                refund.customer_id,
                refund.return_id,
                refund.amount_minor,
                refund.currency.value,
                refund.operation_key,
                refund.gateway_reference,
                refund.status.value,
                refund.created_at_utc or now,
                refund.updated_at_utc or now,
            ),
        )

    for note in state.credit_notes:
        conn.execute(
            """
            INSERT INTO credit_notes (
                credit_note_id, refund_id, customer_id, order_id,
                line_id, amount_minor, currency, created_at_utc
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                note.credit_note_id,
                note.refund_id,
                note.customer_id,
                note.order_id,
                note.line_id,
                note.amount_minor,
                note.currency.value,
                note.created_at_utc or now,
            ),
        )

    for movement in state.stock_movements:
        conn.execute(
            """
            INSERT INTO stock_movements (
                movement_id, sku, delta, bucket, reason,
                order_id, return_id, operation_key, created_at_utc
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                movement.movement_id,
                movement.sku,
                movement.delta,
                movement.bucket.value,
                movement.reason,
                movement.order_id,
                movement.return_id,
                movement.operation_key,
                movement.created_at_utc or now,
            ),
        )

    for event in state.audit_events:
        conn.execute(
            """
            INSERT INTO audit_events (
                audit_id, operation_key, event_type, entity_table,
                entity_id, amount_minor, created_at_utc
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                event.audit_id,
                event.operation_key,
                event.event_type,
                event.entity_table,
                event.entity_id,
                event.amount_minor,
                event.created_at_utc or now,
            ),
        )


def export_world_state(dsn: str, schema_name: str) -> WorldState:
    """Read back the complete commerce state of an isolated run schema deterministically."""
    with connect_schema(dsn, schema_name) as conn:
        customers = [
            CustomerRecord(
                customer_id=r["customer_id"],
                full_name=r["full_name"],
                email=r["email"],
                currency=CurrencyCode(r["currency"]),
                created_at_utc=r["created_at_utc"],
            )
            for r in conn.execute("SELECT * FROM customers ORDER BY customer_id").fetchall()
        ]
        products = [
            ProductRecord(
                sku=r["sku"],
                name=r["name"],
                unit_price_minor=r["unit_price_minor"],
                currency=CurrencyCode(r["currency"]),
                available_stock=r["available_stock"],
                quarantined_stock=r["quarantined_stock"],
                updated_at_utc=r["updated_at_utc"],
            )
            for r in conn.execute("SELECT * FROM products ORDER BY sku").fetchall()
        ]
        orders = [
            OrderRecord(
                order_id=r["order_id"],
                customer_id=r["customer_id"],
                status=OrderStatus(r["status"]),
                total_minor=r["total_minor"],
                currency=CurrencyCode(r["currency"]),
                created_at_utc=r["created_at_utc"],
                updated_at_utc=r["updated_at_utc"],
            )
            for r in conn.execute("SELECT * FROM orders ORDER BY order_id").fetchall()
        ]
        order_lines = [
            OrderLineRecord(
                line_id=r["line_id"],
                order_id=r["order_id"],
                sku=r["sku"],
                ordered_qty=r["ordered_qty"],
                returned_qty=r["returned_qty"],
                unit_price_minor=r["unit_price_minor"],
                currency=CurrencyCode(r["currency"]),
            )
            for r in conn.execute("SELECT * FROM order_lines ORDER BY line_id").fetchall()
        ]
        payments = [
            PaymentRecord(
                payment_id=r["payment_id"],
                order_id=r["order_id"],
                customer_id=r["customer_id"],
                captured_minor=r["captured_minor"],
                currency=CurrencyCode(r["currency"]),
                status=PaymentStatus(r["status"]),
                created_at_utc=r["created_at_utc"],
            )
            for r in conn.execute("SELECT * FROM payments ORDER BY payment_id").fetchall()
        ]
        refunds = [
            RefundRecord(
                refund_id=r["refund_id"],
                payment_id=r["payment_id"],
                order_id=r["order_id"],
                customer_id=r["customer_id"],
                return_id=r["return_id"],
                amount_minor=r["amount_minor"],
                currency=CurrencyCode(r["currency"]),
                operation_key=r["operation_key"],
                gateway_reference=r["gateway_reference"],
                status=RefundStatus(r["status"]),
                created_at_utc=r["created_at_utc"],
                updated_at_utc=r["updated_at_utc"],
            )
            for r in conn.execute("SELECT * FROM refunds ORDER BY refund_id").fetchall()
        ]
        returns = [
            ReturnRecord(
                return_id=r["return_id"],
                order_id=r["order_id"],
                line_id=r["line_id"],
                customer_id=r["customer_id"],
                sku=r["sku"],
                quantity=r["quantity"],
                condition=ReturnCondition(r["condition"]),
                inspection_status=InspectionStatus(r["inspection_status"]),
                refunded_qty=r["refunded_qty"],
                created_at_utc=r["created_at_utc"],
                updated_at_utc=r["updated_at_utc"],
            )
            for r in conn.execute("SELECT * FROM returns ORDER BY return_id").fetchall()
        ]
        credit_notes = [
            CreditNoteRecord(
                credit_note_id=r["credit_note_id"],
                refund_id=r["refund_id"],
                customer_id=r["customer_id"],
                order_id=r["order_id"],
                line_id=r["line_id"],
                amount_minor=r["amount_minor"],
                currency=CurrencyCode(r["currency"]),
                created_at_utc=r["created_at_utc"],
            )
            for r in conn.execute("SELECT * FROM credit_notes ORDER BY credit_note_id").fetchall()
        ]
        stock_movements = [
            StockMovementRecord(
                movement_id=r["movement_id"],
                sku=r["sku"],
                delta=r["delta"],
                bucket=StockBucket(r["bucket"]),
                reason=r["reason"],
                order_id=r["order_id"],
                return_id=r["return_id"],
                operation_key=r["operation_key"],
                created_at_utc=r["created_at_utc"],
            )
            for r in conn.execute(
                "SELECT * FROM stock_movements ORDER BY movement_id"
            ).fetchall()
        ]
        audit_events = [
            AuditEventRecord(
                audit_id=r["audit_id"],
                operation_key=r["operation_key"],
                event_type=r["event_type"],
                entity_table=r["entity_table"],
                entity_id=r["entity_id"],
                amount_minor=r["amount_minor"],
                created_at_utc=r["created_at_utc"],
            )
            for r in conn.execute("SELECT * FROM audit_events ORDER BY audit_id").fetchall()
        ]

    return WorldState(
        customers=customers,
        products=products,
        orders=orders,
        order_lines=order_lines,
        payments=payments,
        refunds=refunds,
        returns=returns,
        credit_notes=credit_notes,
        stock_movements=stock_movements,
        audit_events=audit_events,
    )
