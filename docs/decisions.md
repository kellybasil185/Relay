# Relay Decision Log

Kelly owns the business rules and evaluation policy. Unresolved policy or environment choices are recorded here rather than assumed silently.

## D-001: Local PostgreSQL runtime for R2+
- **Status:** Decided (2026-12-20)
- **Decision:** Docker Desktop (`29.10.2`, `/Applications/Docker.app`) and Homebrew PostgreSQL (`19.0`, `/opt/homebrew/bin/psql`) are installed locally for Relay (`compose.yaml` uses `postgres:16-alpine`) and future projects. Start either Docker Desktop (`docker compose up -d`) or `brew services start postgresql@19` when running PostgreSQL-backed tests.
- **Owner:** Kelly

## D-002: Unrelated control order `ORD1083` return eligibility in `returned_cable` fixture
- **Status:** Proposed (implemented in R1, open for Kelly review)
- **Context:** Section 4 requires testing a "refund applied to the wrong customer" with the same plausible final message while keeping unrelated customer records unchanged. Because `issue_refund` requires a valid `return_id`, `returned_cable` v1 seeds `CUST-102` (`Kwame Mensah`, same surname as `CUST-101` `Ama Mensah`) with a similar order `ORD1083` and inspected return `RET-1083-1`.
- **Question:** Confirm whether `ORD1083` should keep `RET-1083-1` (allowing a realistic tool-level refund to the wrong customer) or have no open return.
- **Owner:** Kelly

## D-003: Quarantine stock handling for damaged returns
- **Status:** Open (needed for R2 and Section 11 interview scenario)
- **Context:** Section 6 and Section 11 require damaged returns to move to quarantine rather than saleable stock without altering unrelated cases. R1 models both `available_stock` and `quarantined_stock` on `ProductRecord` and `StockBucket.QUARANTINE` on `StockMovementRecord`.
- **Question:** Confirm whether a damaged return still triggers a full refund of 10,000 pesewas (with stock routed to `quarantine`) or requires supervisor approval / partial deduction in any scenario.
- **Owner:** Kelly

## D-004: Git commit and push policy for `origin`
- **Status:** Decided for R1 (2026-12-20)
- **Decision:** Commit and push R1 to `origin/main` (`https://github.com/kellybasil185/Relay.git`).
- **Owner:** Kelly
