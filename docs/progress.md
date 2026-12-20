# Relay Progress Log

Updated at each package handover so another session can resume cleanly.

## Current status

| Package | Status | Exit check |
| --- | --- | --- |
| R1 Contracts and fixtures | Complete (`22 passed`, lint clean) | Invalid tools fail schema validation. Reset produces identical canonical snapshots. |
| R2 Commerce service | Complete (`14 passed`, full suite `36 passed`, lint clean) | Refund, retry and concurrent stock tests preserve all balances. |
| R3 Runner and replay | Complete (`6 passed`, full suite `42 passed`, lint clean) | Scripted actions run against a stub. Replay identifies a deliberately changed event. |
| R4 Graders | Complete (`5 passed`, full suite `47 passed`, lint clean) | Both valid paths pass. Wrong account and missing writes fail with row evidence. |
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

### 2026-12-20 — Package R2 (Commerce service)
- Provisioned local PostgreSQL `relay` role/database and added `psycopg[binary]` to `pyproject.toml`.
- Implemented per-run isolated PostgreSQL schemas and DDL migration (`src/relay/storage/migrations/001_commerce_schema.sql`, `src/relay/storage/postgres.py`) with `BIGINT` minor units, `CHECK` invariants, deterministic seeding, and canonical snapshot export.
- Implemented offline thread-safe `SimulatedPaymentGateway` (`src/relay/commerce/gateway.py`) supporting `normal`, `lose_ack`, `decline`, `unavailable`, and temporary status-query outage modes.
- Implemented transactional `CommerceService` (`src/relay/commerce/service.py`) and tool-layer gate `CommerceToolAdapter` (`src/relay/commerce/tool_adapter.py`) covering `get_order`, `get_return`, `get_credit_note`, `issue_refund` (3-phase pending/query/finalize-once protocol + idempotency + saleable/quarantine routing), and `create_order` (row-locked stock allocation + idempotency).
- Added R2 PostgreSQL acceptance suite `tests/commerce/test_r2_commerce_service.py` (14 tests) covering isolation, O2C014 evidence, damaged-return quarantine, retries, changed-payload conflicts, lost-ack recovery, competing stock writes, and concurrent refund races.
- Updated `.github/workflows/ci.yml` to run migrations and PostgreSQL tests against a clean `postgres:16-alpine` service container.
- Next unblocked package: **R3 (Runner and replay)** (plus R5 inspector prototype against example events).

### 2026-12-20 — Package R3 (Runner and replay)
- Added dedicated `relay_meta` PostgreSQL evidence schema (`002_evaluation_store.sql`) and `EvidenceStore` (`InMemoryEvidenceStore` + `PostgresEvidenceStore`) completely outside resettable per-run commerce schemas.
- Implemented `RelayRunner` (`reset`, `step`, `run_agent`, `replay`) with `StubEnvironmentBackend` and `PostgresCommerceBackend`, action budget truncation, provider failure separation, and first-divergence replay detection.
- Added offline deterministic `ScriptedAgent`, `ProviderFailureAgent`, and all four `O2C014` reference attempts (`valid_direct`, `valid_retry`, `false_success`, `wrong_customer`) sharing the same plausible final message.
- Wired `relay replay <run_id>` CLI command and `make replay RUN=<id>`.
- Added R3 acceptance tests `tests/replay/test_r3_runner_and_replay.py` (6 passed; full suite 42 passed).
- Next unblocked package: **R4 (Graders)**.

### 2026-12-20 — Package R4 (Graders, rewards, and damaged-return variant)
- Implemented `CompositeStateGrader` (`state.py`, `process.py`, `aggregate.py`) with row-level `EvidencePointer`s, `35/25/20/20` diagnostic weight renormalization, hard-fail overrides, `REVIEW` on missing evidence, and `INVALID` on infrastructure/provider errors.
- Implemented blind `TranscriptOnlyJudge` (no DB access) and `EvidenceAwareJudge` with prompt version and input recording.
- Implemented independent versioned reward policies (`BinaryRewardPolicy`, `WeightedDiagnosticRewardPolicy`, `ConstrainedRewardPolicy`) in `src/relay/rewards/policies.py`.
- Added `O2C014_DAMAGED` held-out condition variant (`returned_cable_damaged` fixture) demonstrating quarantine stock movement without altering `O2C014`.
- Added R4 acceptance tests `tests/grading/test_r4_graders_and_rewards.py` (5 passed; full suite 47 passed).
- Next unblocked packages: **R5 (Inspector)**, **R6 (Provider and experiments)**, **R7 (Learning extension)**.
