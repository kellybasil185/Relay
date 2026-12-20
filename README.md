# Relay

Enterprise agent evaluation, deterministic commerce environment, and reward design.

Relay separates what an agent says in chat from what actually happened in business records. Tasks run in isolated, resettable environments with typed tools, immutable event traces, independent graders, and versioned reward policies.

## Repository layout

- `src/relay/contracts/` — scenario, action, observation, event, snapshot, and verdict schemas
- `src/relay/tools/` — tool registry, strict argument validation, and agent permissions
- `src/relay/commerce/` — order, refund, stock, and simulated payment services (R2)
- `src/relay/engine/` — runner, reset, action budget, replay, and run manifest (R3)
- `src/relay/graders/` — state, process, rubric, judge, and aggregation graders (R4)
- `src/relay/rewards/` — binary, weighted, and constrained reward policies (R4/R6)
- `src/relay/storage/` — run records, snapshots, and migrations (R2/R3)
- `src/relay/web/` — FastAPI routes, templates, and trace inspector (R5)
- `cases/commerce/` — public task instructions and versioned fixture identifiers
- `evaluation/` — private expected states, reviewer labels, and adjudications
- `tests/` — contracts, commerce, replay, grading, and browser tests
- `docs/` — decisions, progress log, rules, and guides

## Quickstart

```bash
make setup
make test
```

See [PROJECT_PLAN.md](PROJECT_PLAN.md) for architecture and work packages, and [docs/progress.md](docs/progress.md) for current package status.
