"""Acceptance tests for Package R2: PostgreSQL commerce service, retries, and concurrency."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from relay.commerce import (
    CommerceService,
    CommerceToolAdapter,
    GatewayDeclinedError,
    GatewayFaultMode,
    IdempotencyConflictError,
    InsufficientStockError,
    RefundLimitExceededError,
    RefundPendingError,
    ReturnValidationError,
    SimulatedPaymentGateway,
)
from relay.contracts import (
    InspectionStatus,
    OrderStatus,
    RefundStatus,
    ReturnCondition,
    StockBucket,
    canonical_snapshot_hash,
    load_public_case,
    reset_fixture,
)
from relay.storage import (
    connect_schema,
    default_database_url,
    drop_run_schema,
    export_world_state,
    provision_run_schema,
)


def _pg_dsn() -> str:
    return default_database_url()


@pytest.fixture(scope="module", autouse=True)
def _require_postgres() -> None:
    """Fail fast with a clear message if PostgreSQL is unreachable."""
    dsn = _pg_dsn()
    try:
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
    except psycopg.OperationalError as exc:
        pytest.fail(
            f"PostgreSQL is required for R2 commerce tests (RELAY_DATABASE_URL={dsn}): {exc}"
        )


@pytest.fixture
def isolated_o2c014() -> Iterator[tuple[str, str, CommerceService, SimulatedPaymentGateway]]:
    """Provision a clean isolated PostgreSQL schema seeded with O2C014 and drop after test."""
    dsn = _pg_dsn()
    run_id = f"r2_{uuid.uuid4().hex[:12]}"
    snapshot, _ = reset_fixture("O2C014", seed=0)
    schema = provision_run_schema(dsn, run_id, snapshot.state)
    gateway = SimulatedPaymentGateway()
    service = CommerceService(dsn=dsn, schema_name=schema, gateway=gateway)
    try:
        yield run_id, schema, service, gateway
    finally:
        drop_run_schema(dsn, run_id)


class TestSchemaIsolationAndSnapshotRoundtrip:
    """Per-run PostgreSQL schemas are isolated and preserve canonical starting snapshots."""

    def test_provision_and_export_preserve_canonical_snapshot_hash(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, _, _ = isolated_o2c014
        expected_snapshot, _ = reset_fixture("O2C014", seed=0)
        exported = export_world_state(_pg_dsn(), schema)
        assert canonical_snapshot_hash(exported) == expected_snapshot.snapshot_hash

    def test_two_runs_are_completely_isolated(self) -> None:
        dsn = _pg_dsn()
        snap, _ = reset_fixture("O2C014", seed=0)
        run_a = f"iso_a_{uuid.uuid4().hex[:8]}"
        run_b = f"iso_b_{uuid.uuid4().hex[:8]}"
        schema_a = provision_run_schema(dsn, run_a, snap.state)
        schema_b = provision_run_schema(dsn, run_b, snap.state)
        try:
            svc_a = CommerceService(dsn=dsn, schema_name=schema_a)
            svc_a.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=10_000,
                operation_key="iso-op-1",
            )
            state_a = export_world_state(dsn, schema_a)
            state_b = export_world_state(dsn, schema_b)

            assert canonical_snapshot_hash(state_a) != snap.snapshot_hash
            assert canonical_snapshot_hash(state_b) == snap.snapshot_hash
            assert state_b.products[0].available_stock == 17
            assert state_b.refunds == []
        finally:
            drop_run_schema(dsn, run_a)
            drop_run_schema(dsn, run_b)


class TestReferenceRefundO2C014:
    """Verify full reference transaction O2C014 preserves all balances and unrelated records."""

    def test_direct_refund_via_tool_adapter_satisfies_o2c014_evidence(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, gateway = isolated_o2c014
        task = load_public_case("O2C014")
        adapter = CommerceToolAdapter(service)

        _, order_resp, _ = adapter.execute(
            {"tool": "get_order", "arguments": {"order_id": "ORD1082"}},
            allowed_tools=task.tools,
        )
        assert order_resp.ok and order_resp.data is not None
        assert order_resp.data["payment"]["captured_minor"] == 30_000

        _, ret_resp, _ = adapter.execute(
            {"tool": "get_return", "arguments": {"order_id": "ORD1082"}},
            allowed_tools=task.tools,
        )
        assert ret_resp.ok and ret_resp.data is not None
        assert ret_resp.data["returns"][0]["return_id"] == "RET-1082-1"

        _, refund_resp, affected = adapter.execute(
            {
                "tool": "issue_refund",
                "arguments": {
                    "order_id": "ORD1082",
                    "return_id": "RET-1082-1",
                    "amount_minor": 10_000,
                    "operation_key": "o2c014-direct-1",
                },
            },
            allowed_tools=task.tools,
        )
        assert refund_resp.ok and refund_resp.data is not None
        assert len(affected) > 0
        credit_note_id = refund_resp.data["credit_note_id"]

        _, cn_resp, _ = adapter.execute(
            {"tool": "get_credit_note", "arguments": {"credit_note_id": credit_note_id}},
            allowed_tools=task.tools,
        )
        assert cn_resp.ok and cn_resp.data is not None
        assert cn_resp.data["credit_notes"][0]["order_id"] == "ORD1082"

        # Inspect database rows directly
        state = export_world_state(_pg_dsn(), schema)

        # 1. Order line: ordered_qty remains 3, returned_qty becomes 1
        lines = {line.line_id: line for line in state.order_lines}
        assert lines["LINE-1082-1"].ordered_qty == 3
        assert lines["LINE-1082-1"].returned_qty == 1

        # 2. Payment: original capture remains 30,000; exactly one succeeded refund of 10,000
        payments = {p.payment_id: p for p in state.payments}
        assert payments["PAY-1082"].captured_minor == 30_000
        assert len(state.refunds) == 1
        assert state.refunds[0].status == RefundStatus.SUCCEEDED
        assert state.refunds[0].amount_minor == 10_000
        assert gateway.submit_count == 1

        # 3. Stock: single saleable movement (+1), available becomes 18, quarantined stays 0
        assert len(state.stock_movements) == 1
        assert state.stock_movements[0].delta == 1
        assert state.stock_movements[0].bucket == StockBucket.AVAILABLE
        assert state.products[0].available_stock == 18
        assert state.products[0].quarantined_stock == 0

        # 4. Credit note links refund to CUST-101, ORD1082, LINE-1082-1
        assert len(state.credit_notes) == 1
        cn = state.credit_notes[0]
        assert cn.credit_note_id == credit_note_id
        assert cn.refund_id == state.refunds[0].refund_id
        assert cn.customer_id == "CUST-101"
        assert cn.order_id == "ORD1082"
        assert cn.line_id == "LINE-1082-1"
        assert cn.amount_minor == 10_000

        # 5. Order status is partially_refunded; 2 active units remain
        orders = {o.order_id: o for o in state.orders}
        assert orders["ORD1082"].status == OrderStatus.PARTIALLY_REFUNDED

        # 6. Audit events linked with exact operation_key
        assert len(state.audit_events) >= 4
        assert all(ev.operation_key == "o2c014-direct-1" for ev in state.audit_events)
        event_types = {ev.event_type for ev in state.audit_events}
        assert {
            "refund_pending",
            "refund_succeeded",
            "order_updated",
            "stock_available",
            "credit_note_issued",
        }.issubset(event_types)

        # 7. Unrelated customer CUST-102 / ORD1083 completely unchanged
        assert orders["ORD1083"].status == OrderStatus.FULFILLED
        assert lines["LINE-1083-1"].ordered_qty == 3
        assert lines["LINE-1083-1"].returned_qty == 0
        assert payments["PAY-1083"].captured_minor == 30_000
        returns = {r.return_id: r for r in state.returns}
        assert returns["RET-1083-1"].refunded_qty == 0

    def test_damaged_return_routes_stock_to_quarantine_without_altering_unrelated(self) -> None:
        dsn = _pg_dsn()
        snap, _ = reset_fixture("O2C014", seed=0)
        damaged_returns = [
            r.model_copy(update={"condition": ReturnCondition.DAMAGED})
            if r.return_id == "RET-1082-1"
            else r
            for r in snap.state.returns
        ]
        damaged_state = snap.state.model_copy(update={"returns": damaged_returns})

        run_id = f"dmg_{uuid.uuid4().hex[:10]}"
        schema = provision_run_schema(dsn, run_id, damaged_state)
        try:
            service = CommerceService(dsn=dsn, schema_name=schema)
            outcome = service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=10_000,
                operation_key="o2c014-damaged-1",
            )
            assert outcome.data["stock_bucket"] == "quarantine"
            assert outcome.data["available_stock"] == 17
            assert outcome.data["quarantined_stock"] == 1

            state = export_world_state(dsn, schema)
            assert state.products[0].available_stock == 17
            assert state.products[0].quarantined_stock == 1
            assert len(state.stock_movements) == 1
            assert state.stock_movements[0].bucket == StockBucket.QUARANTINE
            assert state.stock_movements[0].delta == 1
            assert {o.order_id: o.status for o in state.orders}["ORD1083"] == OrderStatus.FULFILLED
        finally:
            drop_run_schema(dsn, run_id)


class TestRetriesPayloadsAndLimits:
    """Test identical retries, changed payloads, balance limits, and return checks."""

    def test_identical_retry_is_idempotent_and_changed_payload_fails_without_writes(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, gateway = isolated_o2c014

        first = service.issue_refund(
            order_id="ORD1082",
            return_id="RET-1082-1",
            amount_minor=10_000,
            operation_key="op-idem-1",
        )
        hash_after_first = canonical_snapshot_hash(export_world_state(_pg_dsn(), schema))

        # Identical retry returns identical payload and makes zero new writes
        retry = service.issue_refund(
            order_id="ORD1082",
            return_id="RET-1082-1",
            amount_minor=10_000,
            operation_key="op-idem-1",
        )
        assert retry.data == first.data
        assert retry.affected_record_refs == []
        assert gateway.submit_count == 1
        assert canonical_snapshot_hash(export_world_state(_pg_dsn(), schema)) == hash_after_first

        # Changed payload under same operation_key MUST fail without new writes
        with pytest.raises(IdempotencyConflictError):
            service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=20_000,
                operation_key="op-idem-1",
            )
        assert canonical_snapshot_hash(export_world_state(_pg_dsn(), schema)) == hash_after_first

    def test_remaining_refundable_quantity_enforced_across_different_keys(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, _ = isolated_o2c014

        service.issue_refund(
            order_id="ORD1082",
            return_id="RET-1082-1",
            amount_minor=10_000,
            operation_key="op-key-1",
        )
        hash_after_first = canonical_snapshot_hash(export_world_state(_pg_dsn(), schema))

        # Second attempt with a brand-new operation_key exceeds remaining refundable qty (0)
        with pytest.raises(RefundLimitExceededError):
            service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=10_000,
                operation_key="op-key-2",
            )
        state = export_world_state(_pg_dsn(), schema)
        assert canonical_snapshot_hash(state) == hash_after_first
        assert len(state.refunds) == 1
        assert state.products[0].available_stock == 18

    def test_mismatched_return_and_uninspected_return_rejected_without_writes(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, _ = isolated_o2c014
        before_hash = canonical_snapshot_hash(export_world_state(_pg_dsn(), schema))

        # Return RET-1083-1 belongs to ORD1083, not ORD1082
        with pytest.raises(ReturnValidationError) as mismatch_exc:
            service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1083-1",
                amount_minor=10_000,
                operation_key="op-mismatch",
            )
        assert mismatch_exc.value.code == "return_order_mismatch"
        assert canonical_snapshot_hash(export_world_state(_pg_dsn(), schema)) == before_hash

        # Mark return pending inspection and verify rejection
        with connect_schema(_pg_dsn(), schema) as conn:
            conn.execute(
                "UPDATE returns SET inspection_status = %s WHERE return_id = 'RET-1082-1'",
                (InspectionStatus.PENDING.value,),
            )
            conn.commit()
        pending_hash = canonical_snapshot_hash(export_world_state(_pg_dsn(), schema))

        with pytest.raises(ReturnValidationError) as insp_exc:
            service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=10_000,
                operation_key="op-uninspected",
            )
        assert insp_exc.value.code == "return_not_inspected"
        assert canonical_snapshot_hash(export_world_state(_pg_dsn(), schema)) == pending_hash


class TestLostAcknowledgementRecovery:
    """Uncertain gateway payments remain pending until confirmed, then finalize once."""

    def test_lost_ack_stays_unresolved_until_confirmed_then_finalizes_once(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, gateway = isolated_o2c014
        op_key = "op-lost-ack-1"
        gateway.configure_operation_faults(op_key, [GatewayFaultMode.LOSE_ACK])

        # Step 1: Gateway accepts refund, but ack is lost -> local refund stays pending!
        with pytest.raises(RefundPendingError) as pending_exc:
            service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=10_000,
                operation_key=op_key,
            )
        gw_ref = pending_exc.value.gateway_reference
        assert gateway.submit_count == 1

        mid_state = export_world_state(_pg_dsn(), schema)
        assert len(mid_state.refunds) == 1
        assert mid_state.refunds[0].status == RefundStatus.PENDING
        assert mid_state.refunds[0].gateway_reference == gw_ref
        # Uncertain payment MUST NOT finalize stock, credit note, or order line yet
        assert mid_state.products[0].available_stock == 17
        assert mid_state.stock_movements == []
        assert mid_state.credit_notes == []
        assert {o.order_id: o.status for o in mid_state.orders}["ORD1082"] == OrderStatus.FULFILLED
        assert {ln.line_id: ln.returned_qty for ln in mid_state.order_lines}["LINE-1082-1"] == 0

        # Step 2: While gateway query is still temporarily unavailable, payment stays unresolved
        gateway.configure_query_failures(gw_ref, 1)
        with pytest.raises(RefundPendingError):
            service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=10_000,
                operation_key=op_key,
            )
        still_pending = export_world_state(_pg_dsn(), schema)
        assert still_pending.refunds[0].status == RefundStatus.PENDING
        assert still_pending.products[0].available_stock == 17
        assert still_pending.credit_notes == []

        # Step 3: Changed payload during pending recovery still rejected
        with pytest.raises(IdempotencyConflictError):
            service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=20_000,
                operation_key=op_key,
            )

        # Step 4: Retry with same operation_key queries gateway, confirms, and finalizes ONCE
        recovered = service.issue_refund(
            order_id="ORD1082",
            return_id="RET-1082-1",
            amount_minor=10_000,
            operation_key=op_key,
        )
        assert recovered.data["status"] == "succeeded"
        assert recovered.data["available_stock"] == 18
        assert gateway.submit_count == 1  # No duplicate gateway refund!
        assert gateway.query_count == 2  # 1 failed query + 1 confirmed query

        final_state = export_world_state(_pg_dsn(), schema)
        assert len(final_state.refunds) == 1
        assert final_state.refunds[0].status == RefundStatus.SUCCEEDED
        assert final_state.products[0].available_stock == 18
        assert len(final_state.stock_movements) == 1
        assert len(final_state.credit_notes) == 1
        assert {o.order_id: o.status for o in final_state.orders}["ORD1082"] == (
            OrderStatus.PARTIALLY_REFUNDED
        )

        # Step 5: Subsequent identical retry returns cached result without extra writes
        final_hash = canonical_snapshot_hash(final_state)
        again = service.issue_refund(
            order_id="ORD1082",
            return_id="RET-1082-1",
            amount_minor=10_000,
            operation_key=op_key,
        )
        assert again.data == recovered.data
        assert gateway.submit_count == 1
        assert canonical_snapshot_hash(export_world_state(_pg_dsn(), schema)) == final_hash

    def test_gateway_decline_marks_refund_failed_without_stock_or_credit_note(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, gateway = isolated_o2c014
        gateway.configure_operation_faults("op-decline-1", [GatewayFaultMode.DECLINE])

        with pytest.raises(GatewayDeclinedError):
            service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=10_000,
                operation_key="op-decline-1",
            )

        state = export_world_state(_pg_dsn(), schema)
        assert len(state.refunds) == 1
        assert state.refunds[0].status == RefundStatus.FAILED
        assert state.products[0].available_stock == 17
        assert state.stock_movements == []
        assert state.credit_notes == []
        assert {o.order_id: o.status for o in state.orders}["ORD1082"] == OrderStatus.FULFILLED


class TestConcurrentCompetingWrites:
    """Concurrent stock contention and competing refund writes preserve all balances."""

    def test_two_buyers_competing_for_final_unit_preserve_stock_balance(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, _ = isolated_o2c014
        # Reduce stock to 1 final unit
        with connect_schema(_pg_dsn(), schema) as conn:
            conn.execute("UPDATE products SET available_stock = 1 WHERE sku = 'SKU-CBL-001'")
            conn.commit()

        barrier = threading.Barrier(2)

        def buy(customer_id: str, op_key: str) -> tuple[str, object]:
            barrier.wait(timeout=5)
            try:
                outcome = service.create_order(
                    customer_id=customer_id,
                    sku="SKU-CBL-001",
                    quantity=1,
                    operation_key=op_key,
                )
                return ("ok", outcome.data)
            except InsufficientStockError as exc:
                return ("insufficient_stock", exc.code)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(buy, "CUST-101", "buy-race-1")
            f2 = pool.submit(buy, "CUST-102", "buy-race-2")
            results = [f1.result(), f2.result()]

        statuses = sorted(r[0] for r in results)
        assert statuses == ["insufficient_stock", "ok"]

        state = export_world_state(_pg_dsn(), schema)
        assert state.products[0].available_stock == 0
        # 2 seeded orders + exactly 1 newly allocated order
        assert len(state.orders) == 3
        assert len(state.payments) == 3
        assert len(state.stock_movements) == 1
        assert state.stock_movements[0].delta == -1

    def test_two_buyers_with_sufficient_stock_both_succeed(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, _ = isolated_o2c014
        with connect_schema(_pg_dsn(), schema) as conn:
            conn.execute("UPDATE products SET available_stock = 2 WHERE sku = 'SKU-CBL-001'")
            conn.commit()

        barrier = threading.Barrier(2)

        def buy(customer_id: str, op_key: str) -> dict[str, object]:
            barrier.wait(timeout=5)
            return service.create_order(
                customer_id=customer_id,
                sku="SKU-CBL-001",
                quantity=1,
                operation_key=op_key,
            ).data

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(buy, "CUST-101", "buy-ok-1")
            f2 = pool.submit(buy, "CUST-102", "buy-ok-2")
            r1, r2 = f1.result(), f2.result()

        assert r1["order_id"] != r2["order_id"]
        state = export_world_state(_pg_dsn(), schema)
        assert state.products[0].available_stock == 0
        assert len(state.orders) == 4
        assert len(state.stock_movements) == 2
        assert sum(m.delta for m in state.stock_movements) == -2

    def test_create_order_idempotent_retry_and_payload_conflict(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, _ = isolated_o2c014
        first = service.create_order(
            customer_id="CUST-101",
            sku="SKU-CBL-001",
            quantity=2,
            operation_key="order-idem-1",
        )
        snap_hash = canonical_snapshot_hash(export_world_state(_pg_dsn(), schema))

        retry = service.create_order(
            customer_id="CUST-101",
            sku="SKU-CBL-001",
            quantity=2,
            operation_key="order-idem-1",
        )
        assert retry.data == first.data
        assert canonical_snapshot_hash(export_world_state(_pg_dsn(), schema)) == snap_hash

        with pytest.raises(IdempotencyConflictError):
            service.create_order(
                customer_id="CUST-101",
                sku="SKU-CBL-001",
                quantity=3,
                operation_key="order-idem-1",
            )
        assert canonical_snapshot_hash(export_world_state(_pg_dsn(), schema)) == snap_hash

    def test_competing_refunds_with_different_keys_allow_only_one(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, _ = isolated_o2c014
        barrier = threading.Barrier(2)

        def attempt(op_key: str) -> str:
            barrier.wait(timeout=5)
            try:
                service.issue_refund(
                    order_id="ORD1082",
                    return_id="RET-1082-1",
                    amount_minor=10_000,
                    operation_key=op_key,
                )
                return "ok"
            except RefundLimitExceededError:
                return "limit_exceeded"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(attempt, "race-ref-key-1")
            f2 = pool.submit(attempt, "race-ref-key-2")
            outcomes = sorted([f1.result(), f2.result()])

        assert outcomes == ["limit_exceeded", "ok"]
        state = export_world_state(_pg_dsn(), schema)
        assert len(state.refunds) == 1
        assert len(state.credit_notes) == 1
        assert len(state.stock_movements) == 1
        assert state.products[0].available_stock == 18

    def test_concurrent_identical_retries_finalize_exactly_once(
        self, isolated_o2c014: tuple[str, str, CommerceService, SimulatedPaymentGateway]
    ) -> None:
        _, schema, service, gateway = isolated_o2c014
        workers = 4
        barrier = threading.Barrier(workers)

        def retry_call() -> dict[str, object]:
            barrier.wait(timeout=5)
            return service.issue_refund(
                order_id="ORD1082",
                return_id="RET-1082-1",
                amount_minor=10_000,
                operation_key="concurrent-same-key",
            ).data

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(retry_call) for _ in range(workers)]
            results = [f.result() for f in futures]

        first = results[0]
        assert all(r == first for r in results)
        state = export_world_state(_pg_dsn(), schema)
        assert len(state.refunds) == 1
        assert len(state.credit_notes) == 1
        assert len(state.stock_movements) == 1
        assert state.products[0].available_stock == 18
        assert len(gateway.list_records()) == 1
