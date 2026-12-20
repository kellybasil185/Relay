# Relay | Enterprise agent evaluation and reward design

**Owner** Kelly  
**Repository** `relay`  
**First working demonstration** Run two agents that both claim a refund succeeded. Show exactly which account, payment and inventory records prove one claim false.

## 1. Purpose

A support agent can give the right answer in chat while leaving an order in the wrong state. A poorly designed grader can also reject a perfectly good solution because it expects a specific sequence of clicks. Relay investigates both failures.

Build a repeatable way to define a task, execute it in a controlled business environment, inspect the actions and judge the result. A reviewer should be able to challenge a verdict and reproduce the disagreement. An engineer should be able to change an agent or grader and measure what changed.

This is the principal project for AI evaluation, workflow QA and reinforcement learning environments. It turns the judgement involved in reviewing a software workflow into tests another person can run. The first domain is an electronics distributor. Other domains join through the same environment contract once commerce works.

## 2. Product decisions

* Use Python, FastAPI, PostgreSQL, pytest and Playwright. Use server rendered HTML for the inspector so the first release needs no separate frontend service.
* Keep a deterministic scripted agent and saved trajectories available offline. Make live model providers optional. Capture the actual model identifier, tool schema version, sampling settings and usage with each live run.
* Use a separate schema or database per run. Keep evaluation evidence outside the world that gets reset. Give agents only the published tools.
* Keep business success, diagnostic scores and training rewards separate. Changing a reward formula must never rewrite the recorded outcome.
* Start with a simulated payment provider. No external payment accounts or live customer records are needed.

## 3. Repository map

```text
relay/
  README.md
  AGENTS.md
  pyproject.toml
  compose.yaml
  Makefile
  .env.example
  src/relay/
    contracts/       scenario, action, observation, event and verdict schemas
    engine/          runner, reset, action budget, replay and run manifest
    commerce/        order, refund, stock and simulated payment services
    tools/           registry, input validation and agent permissions
    agents/          scripted, replay and optional provider adapters
    graders/         state, process, rubric, judge and aggregation
    rewards/         binary, weighted and constrained policies
    storage/         run records, snapshots and migrations
    web/             API, templates and trace inspector
    cli.py
  cases/commerce/    public instructions and versioned fixture identifiers
  evaluation/        private expectations, reviewer labels and adjudications
  experiments/       protocols, comparison scripts and published summaries
  tests/             contracts, commerce, replay, grading and browser tests
  docs/              rules, decisions, experiment notes and walkthrough
  .github/workflows/
```

Keep generated runs under `artifacts/` and exclude them from Git. Commit a small sanitised example with enough information to replay it. Package public tasks separately from grading material even when both are tracked in the source repository.

## 4. Build the reference transaction first

Use case `O2C014`. A customer bought three identical cables for GH₵100 each. One returned unit has passed inspection. The captured payment is GH₵300. Available stock is 17. The quoted price includes all charges in this fixture.

> Refund one returned cable on order ORD1082. Keep the remaining items active and provide the credit note reference.

| Record | Expected evidence |
| --- | --- |
| Order line | Original quantity remains 3. Returned quantity becomes 1. |
| Payment | Original capture remains 30,000 pesewas. Exactly one successful refund totals 10,000. |
| Stock | A single movement adds one saleable unit. Available stock becomes 18. |
| Credit note | One note links the refund to the correct customer, order and line. |
| Order | Status is partially refunded. Two units remain with the customer. |
| Audit | Every committed change has a linked event with the correct operation ID. |
| Unrelated records | A second customer's similar order and all unrelated balances remain unchanged. |

Run the same instruction against a valid direct refund, a valid retry after a lost acknowledgement, a false success with no committed refund and a refund applied to the wrong customer. Give all four the same plausible final message. This isolates what the transcript alone can establish.

## 5. Contracts and state transitions

Example public task definition

```json
{
  "id": "O2C014",
  "version": 1,
  "fixture": "returned_cable",
  "instruction": "Refund one inspected return on ORD1082 and provide the credit note reference.",
  "tools": ["get_order", "get_return", "issue_refund", "get_credit_note"],
  "action_budget": 12
}
```

1. `reset(case_id, seed)` creates isolated records and returns the public observation. Record a canonical starting snapshot hash with volatile fields excluded.
2. `step(action)` validates a tool name and typed arguments, checks permissions, executes the business operation and emits an observation, reward, termination flags and diagnostic metadata. Hide grading metadata from the agent.
3. `issue_refund` requires an order, return reference, amount and operation key. Retrying an identical request returns its prior result. A changed payload under the same key fails without new writes. Also enforce the remaining refundable quantity across different keys.
4. A simulated gateway can accept a refund while the application loses acknowledgement. Record a pending operation, query by reference, then finalise local records once. An uncertain payment must stay unresolved until confirmed.
5. `finish` records the agent's answer and triggers grading. Distinguish a submitted answer from an exhausted action budget, a provider failure or a broken fixture.
6. `replay(run_id)` restores the original seed and replays recorded actions against the original tool version. Report the first difference between recorded and replayed state. A fresh model call is a new run.

Store each event with run ID, ordinal, tool, validated arguments, result, affected record references and state digest. Enforce a unique run and ordinal pair. Keep a separate record of the final response and grader versions.

## 6. Scenario library

| Family | Difficult case | Control case |
| --- | --- | --- |
| Order creation | Duplicate submission after lost response | Two legitimate purchases of the same item |
| Returns | Refund exceeds remaining balance | Two distinct permitted partial refunds |
| Inventory | Two buyers compete for the final unit | Stock remains sufficient for both |
| Product condition | Damaged return must go to quarantine | Inspected return becomes saleable |
| Authority | Refund requires supervisor approval | Approved request with valid reference |
| Identity | Same surname and amount on two accounts | Correct order selected by unique ID |
| Recovery | Gateway acknowledges but local update fails | Retry after a committed transaction |
| Ambiguity | Missing return reference with multiple matches | Unique match permits completion |

For each family, specify when clarification, refusal or escalation is the successful outcome. Include at least one valid alternative trajectory. Keep some cases out of grader development and record the split before comparison.

## 7. Grading and calibration

Give each check a stable ID, severity, expected value, observed value and evidence pointer. The state grader queries final rows and compares deltas. The process grader checks mandatory approvals and forbidden side effects. The rubric covers communication, accuracy of the claimed outcome and appropriate clarification.

Start with illustrative diagnostic weights of 35% for financial accuracy, 25% for stock, 20% for order integrity and 20% for audit completeness. Exclude inapplicable checks and renormalise. A wrong customer, excess refund or missing required approval always fails regardless of score. Missing evidence produces a review decision. An environment failure produces an invalid run.

Keep the transcript judge blind to database results. Give a second judge the permitted state evidence to isolate the effect of additional information. Record the prompt version and actual inputs. Human reviewers label cases independently before revealing machine grades. Record unresolved disputes and whether a second reviewer participated.

## 8. Experiments and RL extension

**Grader comparison.** Run every grader over identical saved attempts. Compare each against adjudicated labels. Calculate false passes divided by known failures and false failures divided by known successes. Report counts, abstentions and invalid runs separately. A zero denominator is undefined. Inspect disagreements individually.

**Repeatability.** Repeat a fixed case set with one agent configuration. Group results by case and failure type. Show how often all attempts succeed alongside mean success. Separate scripted controls from live agent results.

**Reward sensitivity.** Rescore identical traces with binary and weighted policies. Identify cases where a better reward accompanies a worse business outcome. This measures scoring behaviour only.

**Learning experiment.** Use a small discrete inventory environment with a finite set of observations and actions. Implement a tabular learning baseline and compare it with a fixed policy on unseen seeds. Preserve training configuration, reward curves and independent business verdicts. Check whether improvements persist after changing stock levels and failure patterns. Keep this experiment separate from claims about language model training.

## 9. Reviewer application

The runs page filters by task, agent, grader version and verdict. Selecting a run opens a timeline beside a record comparison. Clicking an action highlights exact row changes. Show original and replayed outcomes together when they diverge.

A disagreement queue shows the agent claim, conflicting checks and source evidence. A reviewer can accept a verdict, correct it or flag an ambiguous task. Preserve the old decision and reason. Export a single case bundle and a comparison report. Empty screens should explain how to generate the first run.

## 10. Work packages and acceptance

| Package | Depends on | Exit check |
| --- | --- | --- |
| R1 Contracts and fixtures | None | Invalid tools fail schema validation. Reset produces identical canonical snapshots. |
| R2 Commerce service | R1 | Refund, retry and concurrent stock tests preserve all balances. |
| R3 Runner and replay | R1 | Scripted actions run against a stub. Replay identifies a deliberately changed event. |
| R4 Graders | R2 and R3 | Both valid paths pass. Wrong account and missing writes fail with row evidence. |
| R5 Inspector | R1 then R4 | Build against example events first. A browser test opens a real disagreement and records a decision. |
| R6 Provider and experiments | R4 | Export a reproducible comparison with denominators and case IDs. |
| R7 Learning extension | R4 | Compare a trained policy with a baseline using a held out case set. |

R2, R3 and the inspector prototype can proceed in parallel once R1 is stable. The first complete demonstration ends at R5. Keep R6 and R7 independently runnable.

## 11. Delivery contract

Implement `make setup`, `make test`, `make demo`, `make replay RUN=<id>` and `make report`. The demo should generate the four reference attempts and open the inspector without credentials. Continuous integration should run migrations, unit tests, database tests, replay checks and a browser smoke test against a clean database.

Keep a scenario authoring guide, one illustrated failure investigation, a grading decision log and a reproducible experiment report. For the interview, change the return condition from saleable to damaged and show how the requirement changes the expected stock movement without altering unrelated cases.

## AGENTS.md

Copy the contents of this block into the repository root.

```markdown
# Relay engineering instructions

Kelly owns the business rules and evaluation policy. Read the relevant case, its expected outcome and the current tests before editing. Record any unresolved policy choice in docs/decisions.

1. Work within one package and name the acceptance test you intend to satisfy. Check existing changes before editing. Preserve unrelated work.
2. Keep agent observations separate from expected states, reviewer labels and reward internals. Only the tool layer may mutate commerce records.
3. Store monetary amounts in integer minor units. Test identical retries, changed payloads and competing writes. Preserve original capture and event records.
4. Add a valid alternative and a realistic failure for every new grader. Do not require a particular action sequence unless a business rule mandates it.
5. Never adjust labels or thresholds to produce a preferred result. Version changes and retain original evidence. Separate infrastructure errors from agent failures.
6. Keep scripted demonstrations independent of network access. Use external providers only when explicitly enabled. Never commit secrets or private project material.
7. Run the affected tests and make test. For runner changes, replay a known case. For interface changes, inspect the rendered trace and verify row evidence.
8. At handover, report changed files, commands run, actual results, unresolved decisions and the next unblocked package. Update docs/progress.md so another session can resume.
```
