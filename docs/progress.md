# Relay Progress Log

Updated at each package handover so another session can resume cleanly.

## Current status

| Package | Status | Exit check |
| --- | --- | --- |
| R1 Contracts and fixtures | Complete (`22 passed`, lint clean) | Invalid tools fail schema validation. Reset produces identical canonical snapshots. |
| R2 Commerce service | Complete (`14 passed`, lint clean) | Refund, retry and concurrent stock tests preserve all balances. |
| R3 Runner and replay | Complete (`6 passed`, lint clean) | Scripted actions run against a stub. Replay identifies a deliberately changed event. |
| R4 Graders | Complete (`5 passed`, lint clean) | Both valid paths pass. Wrong account and missing writes fail with row evidence. |
| R5 Inspector | Complete (`3 passed`, Playwright Chromium verified) | Build against example events first. Browser test opens a real disagreement and records a decision. |
| R6 Provider and experiments | Complete (`5 passed`, `make report` verified) | Export a reproducible comparison with denominators and case IDs. |
| R7 Learning extension | Complete (`1 passed`, held-out + shifted regime verified) | Compare a trained policy with a baseline using a held out case set. |

## Session log

### 2026-12-20 — Package R1 (Contracts and fixtures)
- Initialized Git repository and configured `origin` -> `https://github.com/kellybasil185/Relay.git`.
- Implemented strict Pydantic v2 contracts under `src/relay/contracts/` enforcing integer minor units, `extra="forbid"`, volatile-field exclusion in canonical snapshot hashes, and separation of `AgentObservation` from evaluation/reward models.
- Implemented `ToolRegistry` (`src/relay/tools/registry.py`), public case `O2C014`, private expectations, and `returned_cable` v1 fixture.

### 2026-12-20 — Package R2 (Commerce service)
- Provisioned local PostgreSQL `relay` role/database and added `psycopg[binary]`.
- Implemented per-run isolated PostgreSQL schemas (`001_commerce_schema.sql`, `src/relay/storage/postgres.py`), offline thread-safe `SimulatedPaymentGateway`, transactional `CommerceService`, and `CommerceToolAdapter`.
- Verified O2C014 balances, damaged-return quarantine routing, idempotency, lost-ack recovery, and concurrent stock/refund contention against PostgreSQL (14 passed).

### 2026-12-20 — Package R3 (Runner and replay)
- Implemented `relay_meta` evidence store (`002_evaluation_store.sql`, `EvidenceStore`), `RelayRunner`, `StubEnvironmentBackend`, `PostgresCommerceBackend`, scripted reference agents, and `make replay RUN=<id>`.
- Verified stub execution, action budget / provider failure separation, and replay divergence detection (6 passed).

### 2026-12-20 — Package R4 (Graders, rewards, and damaged-return variant)
- Implemented `CompositeStateGrader`, blind `TranscriptOnlyJudge`, `EvidenceAwareJudge`, independent reward policies (`binary`, `weighted_diagnostic`, `constrained`), and `O2C014_DAMAGED` held-out case (5 passed).

### 2026-12-20 — Package R5 (Inspector)
- Implemented server-rendered FastAPI trace inspector (`src/relay/web/`), row-level before/after diffing, clickable step highlighting, live replay verification panel, disagreement queue, reviewer adjudication persistence, JSON bundle/comparison exports, and `make demo`.
- Verified empty screen, filters, exports, and end-to-end headless Chromium Playwright flow opening a live disagreement, highlighting modified rows, and persisting a reviewer decision to PostgreSQL (3 passed).

### 2026-12-20 — Package R6 (Provider and experiments)
- Implemented opt-in `OpenAICompatibleProviderAgent` (disabled by default via `RELAY_ENABLE_EXTERNAL_PROVIDERS`) capturing model ID, tool schema version, sampling settings, and usage.
- Implemented reproducible grader comparison (with undefined zero-denominator handling), repeatability study, reward sensitivity study, and `make report` exporting JSON and `experiments/published_summary.md` (5 passed).

### 2026-12-20 — Package R7 (Learning extension) & Delivery Contract
- Implemented discrete tabular Q-learning baseline vs fixed policy on a finite inventory MDP (`src/relay/experiments/rl_inventory.py`), preserving training config, reward curve, independent business verdicts, held-out evaluation, and shifted stock/fault regime evaluation (1 passed).
- Added delivery documentation (`docs/scenario_authoring_guide.md`, `docs/failure_investigation_o2c014.md`), committed sanitised example (`examples/o2c014_valid_direct_sanitised.json`), and full CI pipeline (`.github/workflows/ci.yml`).
- All packages R1–R7 complete and verified.
