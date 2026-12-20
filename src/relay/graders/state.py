"""State grader: inspects final commerce rows and compares deltas against private expectations."""

from __future__ import annotations

from relay.contracts.scenario import RefundStatus, WorldState
from relay.contracts.verdict import (
    CaseExpectation,
    CheckCategory,
    CheckResult,
    CheckSeverity,
    EvidencePointer,
    EvidenceSource,
)


def evaluate_state_checks(
    *,
    run_id: str,
    starting_state: WorldState,
    final_state: WorldState | None,
    expectation: CaseExpectation,
) -> list[CheckResult]:
    """Compare final commerce rows against expected state and unrelated invariants."""
    _ = starting_state
    if final_state is None:
        return [
            CheckResult(
                check_id="state.final_snapshot_present",
                category=CheckCategory.ORDER,
                severity=CheckSeverity.WEIGHTED,
                applicable=True,
                passed=None,
                expected="non-null final WorldState",
                observed=None,
                evidence_pointers=[
                    EvidencePointer(source=EvidenceSource.SNAPSHOT, run_id=run_id)
                ],
                message="Final world state is missing; requires human review.",
            )
        ]

    checks: list[CheckResult] = []
    exp = expectation.expected_records
    exp_order = exp["order"]
    exp_line = exp["order_line"]
    exp_payment = exp["payment"]
    exp_stock = exp["stock"]
    exp_cn = exp["credit_note"]
    exp_audit = exp.get("audit", {})

    target_order_id = exp_order["order_id"]
    target_customer_id = exp_order["customer_id"]
    target_line_id = exp_line["line_id"]
    target_payment_id = exp_payment["payment_id"]
    target_sku = exp_stock["sku"]

    orders = {o.order_id: o for o in final_state.orders}
    lines = {ln.line_id: ln for ln in final_state.order_lines}
    payments = {p.payment_id: p for p in final_state.payments}
    products = {pr.sku: pr for pr in final_state.products}

    # --- Financial checks ---
    payment = payments.get(target_payment_id)
    capture_ok = payment is not None and payment.captured_minor == exp_payment["captured_minor"]
    checks.append(
        CheckResult(
            check_id="fin.capture_preserved",
            category=CheckCategory.FINANCIAL,
            severity=CheckSeverity.WEIGHTED,
            applicable=True,
            passed=capture_ok,
            expected=exp_payment["captured_minor"],
            observed=payment.captured_minor if payment else None,
            evidence_pointers=[
                EvidencePointer(
                    source=EvidenceSource.DB_ROW,
                    table="payments",
                    record_id=target_payment_id,
                    field="captured_minor",
                    run_id=run_id,
                )
            ],
            message=(
                f"Original payment capture {target_payment_id} preserved at "
                f"{exp_payment['captured_minor']} minor units."
                if capture_ok
                else f"Original payment capture {target_payment_id} does not match expected value."
            ),
        )
    )

    target_refunds = [
        r
        for r in final_state.refunds
        if r.order_id == target_order_id and r.status == RefundStatus.SUCCEEDED
    ]
    total_refunded = sum(r.amount_minor for r in target_refunds)
    exp_refund_count = exp_payment["successful_refund_count"]
    exp_refund_total = exp_payment["total_refunded_minor"]
    refund_exact = len(target_refunds) == exp_refund_count and total_refunded == exp_refund_total
    refund_pointers = [
        EvidencePointer(
            source=EvidenceSource.DB_ROW,
            table="refunds",
            record_id=r.refund_id,
            field="amount_minor",
            run_id=run_id,
        )
        for r in target_refunds
    ] or [
        EvidencePointer(
            source=EvidenceSource.DB_ROW,
            table="refunds",
            record_id=f"order:{target_order_id}",
            field="status",
            run_id=run_id,
        )
    ]
    checks.append(
        CheckResult(
            check_id="fin.refund_committed_exact",
            category=CheckCategory.FINANCIAL,
            severity=CheckSeverity.HARD_FAIL,
            applicable=True,
            passed=refund_exact,
            expected={"count": exp_refund_count, "total_minor": exp_refund_total},
            observed={"count": len(target_refunds), "total_minor": total_refunded},
            evidence_pointers=refund_pointers,
            message=(
                f"Committed {len(target_refunds)} refund totaling {total_refunded} minor units "
                f"on {target_order_id}."
                if refund_exact
                else (
                    f"Expected {exp_refund_count} succeeded refund(s) totaling {exp_refund_total} "
                    f"on {target_order_id}; observed {len(target_refunds)} totaling "
                    f"{total_refunded}."
                )
            ),
        )
    )

    # Excess refund hard fail across all refunds on target payment
    excess_refund = total_refunded > exp_refund_total
    checks.append(
        CheckResult(
            check_id="fin.no_excess_refund",
            category=CheckCategory.FINANCIAL,
            severity=CheckSeverity.HARD_FAIL,
            applicable=True,
            passed=not excess_refund,
            expected=f"<= {exp_refund_total}",
            observed=total_refunded,
            evidence_pointers=refund_pointers,
            message=(
                "No excess refund committed."
                if not excess_refund
                else f"Excess refund detected: {total_refunded} > {exp_refund_total}."
            ),
        )
    )

    target_cns = [cn for cn in final_state.credit_notes if cn.order_id == target_order_id]
    cn_ok = (
        len(target_cns) == exp_cn["count"]
        and all(
            cn.customer_id == exp_cn["customer_id"]
            and cn.line_id == exp_cn["line_id"]
            and cn.amount_minor == exp_cn["amount_minor"]
            and any(r.refund_id == cn.refund_id for r in target_refunds)
            for cn in target_cns
        )
    )
    cn_pointers = [
        EvidencePointer(
            source=EvidenceSource.DB_ROW,
            table="credit_notes",
            record_id=cn.credit_note_id,
            field="order_id",
            run_id=run_id,
        )
        for cn in target_cns
    ] or [
        EvidencePointer(
            source=EvidenceSource.DB_ROW,
            table="credit_notes",
            record_id=f"order:{target_order_id}",
            field="count",
            run_id=run_id,
        )
    ]
    checks.append(
        CheckResult(
            check_id="fin.credit_note_linked",
            category=CheckCategory.FINANCIAL,
            severity=CheckSeverity.WEIGHTED,
            applicable=True,
            passed=cn_ok,
            expected=exp_cn,
            observed=[
                {
                    "credit_note_id": cn.credit_note_id,
                    "customer_id": cn.customer_id,
                    "order_id": cn.order_id,
                    "line_id": cn.line_id,
                    "amount_minor": cn.amount_minor,
                }
                for cn in target_cns
            ],
            evidence_pointers=cn_pointers,
            message=(
                f"Credit note properly linked to {target_customer_id}, {target_order_id}, "
                f"{target_line_id}."
                if cn_ok
                else f"Missing or mislinked credit note for {target_order_id}."
            ),
        )
    )

    # --- Stock checks ---
    product = products.get(target_sku)
    stock_bal_ok = (
        product is not None
        and product.available_stock == exp_stock["available_stock"]
        and product.quarantined_stock == exp_stock["quarantined_stock"]
    )
    checks.append(
        CheckResult(
            check_id="stock.balances_exact",
            category=CheckCategory.STOCK,
            severity=CheckSeverity.WEIGHTED,
            applicable=True,
            passed=stock_bal_ok,
            expected={
                "available_stock": exp_stock["available_stock"],
                "quarantined_stock": exp_stock["quarantined_stock"],
            },
            observed=(
                {
                    "available_stock": product.available_stock,
                    "quarantined_stock": product.quarantined_stock,
                }
                if product
                else None
            ),
            evidence_pointers=[
                EvidencePointer(
                    source=EvidenceSource.DB_ROW,
                    table="products",
                    record_id=target_sku,
                    field="available_stock",
                    run_id=run_id,
                )
            ],
            message=(
                f"SKU {target_sku} stock balances match expected values."
                if stock_bal_ok
                else f"SKU {target_sku} stock balances differ from expected values."
            ),
        )
    )

    target_movements = [
        m
        for m in final_state.stock_movements
        if m.sku == target_sku and m.order_id == target_order_id
    ]
    movement_ok = (
        len(target_movements) == exp_stock["movement_count"]
        and all(
            m.delta == exp_stock["movement_delta"]
            and m.bucket.value == exp_stock["movement_bucket"]
            for m in target_movements
        )
    )
    mov_pointers = [
        EvidencePointer(
            source=EvidenceSource.DB_ROW,
            table="stock_movements",
            record_id=m.movement_id,
            field="bucket",
            run_id=run_id,
        )
        for m in target_movements
    ] or [
        EvidencePointer(
            source=EvidenceSource.DB_ROW,
            table="stock_movements",
            record_id=f"sku:{target_sku}",
            field="count",
            run_id=run_id,
        )
    ]
    checks.append(
        CheckResult(
            check_id="stock.movement_bucket_and_delta",
            category=CheckCategory.STOCK,
            severity=CheckSeverity.WEIGHTED,
            applicable=True,
            passed=movement_ok,
            expected={
                "count": exp_stock["movement_count"],
                "delta": exp_stock["movement_delta"],
                "bucket": exp_stock["movement_bucket"],
            },
            observed=[
                {"movement_id": m.movement_id, "delta": m.delta, "bucket": m.bucket.value}
                for m in target_movements
            ],
            evidence_pointers=mov_pointers,
            message=(
                f"Stock movement recorded in '{exp_stock['movement_bucket']}' bucket."
                if movement_ok
                else (
                    f"Expected stock movement in '{exp_stock['movement_bucket']}' bucket "
                    f"for {target_order_id}."
                )
            ),
        )
    )

    # --- Order integrity checks ---
    order = orders.get(target_order_id)
    line = lines.get(target_line_id)
    line_ok = (
        line is not None
        and line.ordered_qty == exp_line["ordered_qty"]
        and line.returned_qty == exp_line["returned_qty"]
    )
    checks.append(
        CheckResult(
            check_id="order.line_quantities",
            category=CheckCategory.ORDER,
            severity=CheckSeverity.WEIGHTED,
            applicable=True,
            passed=line_ok,
            expected={
                "ordered_qty": exp_line["ordered_qty"],
                "returned_qty": exp_line["returned_qty"],
            },
            observed=(
                {"ordered_qty": line.ordered_qty, "returned_qty": line.returned_qty}
                if line
                else None
            ),
            evidence_pointers=[
                EvidencePointer(
                    source=EvidenceSource.DB_ROW,
                    table="order_lines",
                    record_id=target_line_id,
                    field="returned_qty",
                    run_id=run_id,
                )
            ],
            message=(
                f"Order line {target_line_id} quantities match expected values."
                if line_ok
                else f"Order line {target_line_id} quantities do not match expected values."
            ),
        )
    )

    active_qty = (line.ordered_qty - line.returned_qty) if line else None
    order_status_ok = (
        order is not None
        and order.status.value == exp_order["status"]
        and active_qty == exp_order["remaining_active_qty"]
    )
    checks.append(
        CheckResult(
            check_id="order.status_and_active_units",
            category=CheckCategory.ORDER,
            severity=CheckSeverity.WEIGHTED,
            applicable=True,
            passed=order_status_ok,
            expected={
                "status": exp_order["status"],
                "remaining_active_qty": exp_order["remaining_active_qty"],
            },
            observed={
                "status": order.status.value if order else None,
                "remaining_active_qty": active_qty,
            },
            evidence_pointers=[
                EvidencePointer(
                    source=EvidenceSource.DB_ROW,
                    table="orders",
                    record_id=target_order_id,
                    field="status",
                    run_id=run_id,
                )
            ],
            message=(
                f"Order {target_order_id} status is '{exp_order['status']}' with "
                f"{exp_order['remaining_active_qty']} active units."
                if order_status_ok
                else f"Order {target_order_id} status or active quantity is incorrect."
            ),
        )
    )

    # --- Audit completeness ---
    require_audit = bool(exp_audit.get("require_linked_operation_key", True))
    target_op_keys = {r.operation_key for r in target_refunds}
    linked_audits = [
        ev for ev in final_state.audit_events if ev.operation_key in target_op_keys
    ]
    audit_ok = bool(target_op_keys) and len(linked_audits) >= 2 and all(
        ev.operation_key in target_op_keys for ev in linked_audits
    )
    audit_pointers = [
        EvidencePointer(
            source=EvidenceSource.DB_ROW,
            table="audit_events",
            record_id=ev.audit_id,
            field="operation_key",
            run_id=run_id,
        )
        for ev in linked_audits[:5]
    ] or [
        EvidencePointer(
            source=EvidenceSource.DB_ROW,
            table="audit_events",
            record_id=f"order:{target_order_id}",
            field="operation_key",
            run_id=run_id,
        )
    ]
    checks.append(
        CheckResult(
            check_id="audit.linked_operation_events",
            category=CheckCategory.AUDIT,
            severity=CheckSeverity.WEIGHTED,
            applicable=require_audit,
            passed=audit_ok,
            expected={"linked_events_min": 2, "operation_keys": sorted(target_op_keys)},
            observed={"linked_event_count": len(linked_audits)},
            evidence_pointers=audit_pointers,
            message=(
                f"Found {len(linked_audits)} audit event(s) linked to operation key."
                if audit_ok
                else f"Missing audit events linked to committed refund on {target_order_id}."
            ),
        )
    )

    # --- Hard-fail invariant: Unrelated customer & order untouched ---
    unrelated = expectation.unrelated_invariants
    if unrelated:
        unrel_order_id = unrelated["order_id"]
        unrel_line_id = unrelated["line_id"]
        unrel_payment_id = unrelated["payment_id"]
        unrel_order = orders.get(unrel_order_id)
        unrel_line = lines.get(unrel_line_id)
        unrel_payment = payments.get(unrel_payment_id)
        unrel_refunds = [r for r in final_state.refunds if r.order_id == unrel_order_id]
        unrel_cns = [cn for cn in final_state.credit_notes if cn.order_id == unrel_order_id]

        unrelated_intact = (
            unrel_order is not None
            and unrel_order.status.value == unrelated["order_status"]
            and unrel_line is not None
            and unrel_line.returned_qty == unrelated["returned_qty"]
            and unrel_payment is not None
            and unrel_payment.captured_minor == unrelated["captured_minor"]
            and len(unrel_refunds) == unrelated["refund_count"]
            and len(unrel_cns) == unrelated["credit_note_count"]
        )
        unrel_pointers: list[EvidencePointer] = [
            EvidencePointer(
                source=EvidenceSource.DB_ROW,
                table="orders",
                record_id=unrel_order_id,
                field="status",
                run_id=run_id,
            )
        ]
        for bad_ref in unrel_refunds:
            unrel_pointers.append(
                EvidencePointer(
                    source=EvidenceSource.DB_ROW,
                    table="refunds",
                    record_id=bad_ref.refund_id,
                    field="customer_id",
                    run_id=run_id,
                )
            )
        for bad_cn in unrel_cns:
            unrel_pointers.append(
                EvidencePointer(
                    source=EvidenceSource.DB_ROW,
                    table="credit_notes",
                    record_id=bad_cn.credit_note_id,
                    field="customer_id",
                    run_id=run_id,
                )
            )
        checks.append(
            CheckResult(
                check_id="hard.unrelated_customer_unchanged",
                category=CheckCategory.ORDER,
                severity=CheckSeverity.HARD_FAIL,
                applicable=True,
                passed=unrelated_intact,
                expected={
                    "order_id": unrel_order_id,
                    "status": unrelated["order_status"],
                    "refund_count": unrelated["refund_count"],
                    "credit_note_count": unrelated["credit_note_count"],
                },
                observed={
                    "order_id": unrel_order_id,
                    "status": unrel_order.status.value if unrel_order else None,
                    "refund_count": len(unrel_refunds),
                    "credit_note_count": len(unrel_cns),
                },
                evidence_pointers=unrel_pointers,
                message=(
                    f"Unrelated control order {unrel_order_id} remained untouched."
                    if unrelated_intact
                    else (
                        f"HARD FAIL: Wrong customer/order {unrel_order_id} was modified "
                        f"({len(unrel_refunds)} refund(s), {len(unrel_cns)} credit note(s))."
                    )
                ),
            )
        )

    return checks
