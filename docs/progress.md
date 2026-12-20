# Relay Progress Log

Updated at each package handover so another session can resume cleanly.

## Current status

| Package | Status | Exit check |
| --- | --- | --- |
| R1 Contracts and fixtures | Complete (`22 passed`, lint clean) | Invalid tools fail schema validation. Reset produces identical canonical snapshots. |
| R2 Commerce service | Next unblocked (requires local PostgreSQL decision D-001) | Refund, retry and concurrent stock tests preserve all balances. |
| R3 Runner and replay | Next unblocked (can run in parallel with R2) | Scripted actions run against a stub. Replay identifies a deliberately changed event. |
| R4 Graders | Blocked on R2 and R3 | Both valid paths pass. Wrong account and missing writes fail with row evidence. |
| R5 Inspector | Prototype unblocked (full integration blocked on R4) | Build against example events first. Browser test opens a real disagreement and records a decision. |
| R6 Provider and experiments | Blocked on R4 | Export a reproducible comparison with denominators and case IDs. |
| R7 Learning extension | Blocked on R4 | Compare a trained policy with a baseline using a held out case set. |

## Session log

### 2026-12-20 — Package R1 (Contracts and fixtures)
- Initialized Git repository and configured `origin` -> `https://github.com/kellybasil185/Relay.git`.
- Created repository scaffolding (`pyproject.toml`, `Makefile`, `compose.yaml`, `.env.example`, `.gitignore`, `README.md`, `.github/workflows/ci.yml`, `src/relay/` subpackages).
- Implemented strict Pydantic v2 contracts under `src/relay/contracts/` (`common`, `snapshot`, `scenario`, `action`, `observation`, `event`, `verdict`, `fixtures`) enforcing integer minor units, `extra="forbid"`, volatile-field exclusion in canonical snapshot hashes, and strict separation between `AgentObservation` and `CaseExpectation`/`VerdictRecord`/`RewardRecord`.
- Implemented `ToolRegistry` and default commerce tools (`get_order`, `get_return`, `issue_refund`, `get_credit_note`, `finish`) in `src/relay/tools/registry.py`.
- Added public case `cases/commerce/O2C014.json`, private expectations `evaluation/commerce/O2C014.json`, and deterministic `returned_cable` v1 fixture.
- Added R1 acceptance test suite `tests/contracts/test_r1_contracts_and_fixtures.py`.
- Next unblocked packages: **R2 (Commerce service)** and **R3 (Runner and replay)** (plus R5 inspector prototype against example events).
