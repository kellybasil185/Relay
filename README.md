# Relay

Enterprise agent evaluation, deterministic commerce environment, and reward design.

Relay separates what an agent says in chat from what actually happened in business records. Tasks run in isolated, resettable PostgreSQL schemas with strict typed tools, immutable event logs, deterministic replay, row-evidence graders, independent reward policies, and a server-rendered trace inspector.

## Quickstart

```bash
make setup
make test
make demo
```

`make demo` runs all four `O2C014` reference attempts (`valid_direct`, `valid_retry` after lost acknowledgement, `false_success`, and `wrong_customer`) against PostgreSQL with zero external credentials and launches the inspector at `http://127.0.0.1:8000`.

### Delivery Commands

- `make setup` — sync Python 3.12 environment and dev dependencies (`uv`)
- `make test` — run all contract, PostgreSQL commerce, replay, grader, Playwright browser, experiment, and tabular RL tests
- `make lint` — run `ruff check src tests`
- `make demo` — generate the four `O2C014` reference attempts and start the FastAPI inspector (use `uv run --python 3.12 relay demo --no-serve` to seed without launching the server)
- `make replay RUN=<run_id>` — restore the original seed and replay a recorded run from PostgreSQL, reporting the first divergence if any
- `make report` — export reproducible grader comparison, repeatability, reward sensitivity, and tabular RL reports (`artifacts/comparison_report.json`, `artifacts/rl_inventory_report.json`, `experiments/published_summary.md`)

## Repository Layout

- `src/relay/contracts/` — scenario, action, observation, event, canonical snapshot, and verdict schemas
- `src/relay/tools/` — tool registry, strict argument validation, and permission checks
- `src/relay/storage/` — per-run isolated PostgreSQL commerce schemas (`001_commerce_schema.sql`) and `relay_meta` evidence store (`002_evaluation_store.sql`)
- `src/relay/commerce/` — transactional order/refund/stock/credit-note service, simulated payment gateway with fault injection, and tool adapter
- `src/relay/engine/` — `RelayRunner` (`reset`, `step`, `run_agent`, `replay`), stub and PostgreSQL backends
- `src/relay/agents/` — deterministic offline scripted agents, four `O2C014` reference attempts, and opt-in OpenAI-compatible provider adapter
- `src/relay/graders/` — state/process/rubric graders, blind transcript judge, evidence-aware judge, and verdict aggregation
- `src/relay/rewards/` — binary, weighted diagnostic, and constrained reward policies (decoupled from business verdicts)
- `src/relay/web/` — FastAPI server-rendered HTML trace inspector, disagreement queue, reviewer adjudication, and JSON exports
- `src/relay/experiments/` — grader comparison, repeatability, reward sensitivity, and discrete tabular RL inventory baseline
- `cases/commerce/` — public task definitions (`O2C014`, `O2C014_DAMAGED`)
- `evaluation/` — private expected states and adjudicated labels
- `examples/` — committed sanitised replayable run bundle
- `experiments/` — published experiment summary (`experiments/published_summary.md`)
- `docs/` — [decision log](docs/decisions.md), [progress log](docs/progress.md), [scenario authoring guide](docs/scenario_authoring_guide.md), and [O2C014 failure investigation](docs/failure_investigation_o2c014.md)
