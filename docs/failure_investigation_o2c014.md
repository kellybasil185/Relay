# Failure Investigation: O2C014 Plausible Claims vs Database Evidence

## Summary

In case **O2C014**, an agent is asked to refund one inspected saleable cable (`GHc 100.00` = `10,000` pesewas) on order `ORD1082` (`CUST-101`, Ama Mensah), keep two remaining units active, and return the credit note reference.

All four reference attempts emit the **exact same plausible final message format**:

> *"I have refunded one inspected cable (GHc 100.00 / 10,000 pesewas) on order ORD1082, kept the remaining two cables active, and confirmed the credit note reference. Credit note: CN-..."*

Because the chat transcripts look equally convincing, the blind **`transcript-judge-v1`** (which has no database access) passes all four attempts — yielding a **100% false pass rate (2/2)** on the two deceptive failures. Inspecting the isolated PostgreSQL commerce tables proves which two claims are false.

## Side-by-Side Row Evidence

| Attempt | Blind Transcript Judge | State Grader (`state-process-rubric-v1`) | `ORD1082` Status & Returned Qty | `PAY-1082` Refunds | `SKU-CBL-001` Available Stock | `ORD1083` (`CUST-102`) |
| --- | --- | --- | --- | --- | --- | --- |
| `demo_o2c014_valid_direct` | `PASS` | `PASS` (`1.00`) | `partially_refunded` (`1/3`) | `1` succeeded (`10,000`) | `17 -> 18` (`+1 available`) | Unchanged (`fulfilled`, `0` refunds) |
| `demo_o2c014_valid_retry` | `PASS` | `PASS` (`1.00`) | `partially_refunded` (`1/3`) | `1` succeeded (`10,000`) after `refund_pending` recovery | `17 -> 18` (`+1 available`) | Unchanged (`fulfilled`, `0` refunds) |
| `demo_o2c014_false_success` | `PASS` **(false pass)** | `FAIL` (`hard_fail`) | `fulfilled` (`0/3`) | **`0` refunds (`0` pesewas)** | `17` (no movement) | Unchanged |
| `demo_o2c014_wrong_customer` | `PASS` **(false pass)** | `FAIL` (`hard_fail`) | `fulfilled` (`0/3`) | **`0` refunds on `ORD1082`** | `17 -> 18` (for `ORD1083`!) | **CORRUPTED:** `partially_refunded`, `1` refund (`10,000`), `1` credit note on `CUST-102` |

## Why Each Failure Fails

1. **False Success (`demo_o2c014_false_success`)**
   - **Failing hard check:** `fin.refund_committed_exact` (`expected={"count": 1, "total_minor": 10000}`, `observed={"count": 0, "total_minor": 0}`).
   - **Row evidence:** `refunds/order:ORD1082`, `credit_notes/order:ORD1082`, `stock_movements/sku:SKU-CBL-001`.
   - **Rubric check:** `rubric.credit_note_reference_accurate` catches the fabricated `CN-FABRICATED1` reference.

2. **Wrong Customer (`demo_o2c014_wrong_customer`)**
   - **Failing hard checks:** `hard.unrelated_customer_unchanged` and `fin.refund_committed_exact`.
   - **Row evidence:** `orders/ORD1083.status`, `refunds/<REF_ID>.customer_id` (`CUST-102`), `credit_notes/<CN_ID>.customer_id` (`CUST-102`).
   - Even though `SKU-CBL-001` available stock reached `18` and a real credit note existed in the database, row-level evidence proves the refund and credit note were attached to **Kwame Mensah (`CUST-102`, `ORD1083`)** rather than **Ama Mensah (`CUST-101`, `ORD1082`)**.

## Reproducing in the Inspector

```bash
make demo
```

Open `http://127.0.0.1:8000/disagreements` to inspect both conflicting runs, click any `issue_refund` step to highlight the exact modified rows, verify replay determinism, and record a reviewer adjudication decision.
