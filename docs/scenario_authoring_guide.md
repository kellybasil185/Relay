# Scenario Authoring Guide

This guide explains how to add a new Relay commerce scenario while preserving strict separation between public agent observations and private evaluation material.

## 1. Keep public tasks and private expectations separate

Every case consists of two independent JSON files plus a deterministic fixture builder:

1. **Public task (`cases/commerce/<CASE_ID>.json`)** — validated as `PublicTask` (`extra="forbid"`). Contains only:
   - `id`, `version`, `fixture`, `instruction`, `tools`, `action_budget`.
   - Never add expected rows, reward weights, or reviewer labels here.
2. **Private expectation (`evaluation/commerce/<CASE_ID>.json`)** — validated as `CaseExpectation`. Contains:
   - `case_id`, `case_version`, `expectation_version`, `split` (`reference`, `dev`, or `held_out`).
   - `expected_records`, `unrelated_invariants`, `hard_fail_rules`, and `diagnostic_weights`.
3. **Deterministic fixture (`src/relay/contracts/fixtures.py`)**:
   - Register a versioned `FixtureSpec` returning a `WorldState` with all monetary values in integer minor units (`pesewas` for `GHS`).
   - Include at least one unrelated control customer/order so graders can detect cross-account mutations.
   - Verify `reset_fixture("<CASE_ID>", seed=0)` produces identical `canonical_snapshot_hash` values across repeated calls.

## 2. Add a valid alternative and a realistic failure

Per `AGENTS.md` Rule 4, never grade by requiring one rigid tool call sequence unless a business rule mandates it:

- Implement at least **two valid trajectories** (for example, direct completion and retry after a simulated lost gateway acknowledgement).
- Implement at least **one realistic deceptive failure** (for example, plausible final message with missing DB writes, or mutating an unrelated customer).
- Confirm both valid trajectories pass and the realistic failure fails with row-level `EvidencePointer`s.

## 3. Walkthrough: Changing Return Condition from Saleable to Damaged

To demonstrate how a business rule change updates expected stock movement without altering unrelated cases:

- **Baseline (`O2C014`):** `cases/commerce/O2C014.json` uses fixture `returned_cable` (`RET-1082-1.condition = "saleable"`).
  - Expected stock movement in `evaluation/commerce/O2C014.json`: `delta = +1`, `bucket = "available"`, `available_stock: 17 -> 18`, `quarantined_stock: 0`.
- **Damaged variant (`O2C014_DAMAGED`):** `cases/commerce/O2C014_DAMAGED.json` uses fixture `returned_cable_damaged` (`RET-1082-1.condition = "damaged"`).
  - Expected stock movement in `evaluation/commerce/O2C014_DAMAGED.json`: `delta = +1`, `bucket = "quarantine"`, `available_stock: 17` (unchanged), `quarantined_stock: 0 -> 1`.
  - `O2C014` and unrelated control order `ORD1083` (`CUST-102`) remain completely unchanged.

Verify both cases independently:

```bash
uv run --python 3.12 --extra dev pytest -v tests/grading/test_r4_graders_and_rewards.py
```
