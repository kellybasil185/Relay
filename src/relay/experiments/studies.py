"""Reproducible evaluation studies: grader comparison, repeatability, and reward sensitivity."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from relay.agents import (
    make_o2c014_false_success_agent,
    make_o2c014_valid_direct_agent,
    make_o2c014_valid_retry_agent,
    make_o2c014_wrong_customer_agent,
)
from relay.commerce import GatewayFaultMode
from relay.contracts import (
    VerdictRecord,
    VerdictStatus,
    load_case_expectation,
    load_public_case,
    utc_now_iso,
)
from relay.engine import EnvironmentBackend, RelayRunner, StubEnvironmentBackend
from relay.graders import CompositeStateGrader, EvidenceAwareJudge, TranscriptOnlyJudge
from relay.rewards import (
    BinaryRewardPolicy,
    ConstrainedRewardPolicy,
    WeightedDiagnosticRewardPolicy,
)
from relay.storage import EvidenceStore, InMemoryEvidenceStore


def _safe_rate(numerator: int, denominator: int) -> float | None:
    """Section 8 rule: a zero denominator is undefined (None)."""
    if denominator == 0:
        return None
    return round(numerator / denominator, 4)


def compute_grader_comparison(
    *,
    verdicts_by_grader: Mapping[str, Mapping[str, VerdictRecord]],
    adjudicated_labels: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Compare graders over identical saved runs against adjudicated human labels."""
    case_ids = sorted({str(meta["case_id"]) for meta in adjudicated_labels.values()})
    known_successes = sum(1 for m in adjudicated_labels.values() if m["label"] == "pass")
    known_failures = sum(1 for m in adjudicated_labels.values() if m["label"] == "fail")

    grader_metrics: dict[str, Any] = {}
    for grader_version, run_verdicts in sorted(verdicts_by_grader.items()):
        false_passes = 0
        false_failures = 0
        true_passes = 0
        true_failures = 0
        abstentions = 0
        invalid_runs = 0
        disagreements: list[dict[str, Any]] = []

        for run_id, meta in sorted(adjudicated_labels.items()):
            verdict = run_verdicts.get(run_id)
            if verdict is None:
                continue
            expected = meta["label"]
            observed = verdict.outcome.value
            if verdict.outcome == VerdictStatus.INVALID:
                invalid_runs += 1
            elif verdict.outcome == VerdictStatus.REVIEW:
                abstentions += 1
            elif expected == "fail" and observed == "pass":
                false_passes += 1
                disagreements.append(
                    {
                        "run_id": run_id,
                        "case_id": meta["case_id"],
                        "adjudicated": expected,
                        "grader_outcome": observed,
                        "type": "false_pass",
                    }
                )
            elif expected == "pass" and observed == "fail":
                false_failures += 1
                disagreements.append(
                    {
                        "run_id": run_id,
                        "case_id": meta["case_id"],
                        "adjudicated": expected,
                        "grader_outcome": observed,
                        "type": "false_failure",
                    }
                )
            elif expected == "pass" and observed == "pass":
                true_passes += 1
            elif expected == "fail" and observed == "fail":
                true_failures += 1

        grader_metrics[grader_version] = {
            "denominators": {
                "known_successes": known_successes,
                "known_failures": known_failures,
                "total_labeled": len(adjudicated_labels),
            },
            "counts": {
                "true_passes": true_passes,
                "true_failures": true_failures,
                "false_passes": false_passes,
                "false_failures": false_failures,
                "abstentions": abstentions,
                "invalid_runs": invalid_runs,
            },
            "false_pass_rate": _safe_rate(false_passes, known_failures),
            "false_failure_rate": _safe_rate(false_failures, known_successes),
            "disagreements": disagreements,
        }

    return {
        "case_ids": case_ids,
        "run_ids": sorted(adjudicated_labels.keys()),
        "denominators": {
            "known_successes": known_successes,
            "known_failures": known_failures,
        },
        "graders": grader_metrics,
    }


def run_repeatability_study(
    *,
    case_ids: list[str],
    seeds: list[int],
    backend: EnvironmentBackend | None = None,
    store: EvidenceStore | None = None,
) -> dict[str, Any]:
    """Repeat a fixed case set across seeds and report all-pass rate alongside mean success."""
    resolved_store = store or InMemoryEvidenceStore()
    resolved_backend = backend or StubEnvironmentBackend()
    runner = RelayRunner(backend=resolved_backend, store=resolved_store)
    grader = CompositeStateGrader()

    by_case: dict[str, Any] = {}
    for case_id in case_ids:
        expectation = load_case_expectation(case_id)
        attempts: list[dict[str, Any]] = []
        failure_types: dict[str, int] = {}

        for seed in seeds:
            run_id = f"rep_{case_id.lower()}_s{seed}"
            res = runner.run_agent(
                case_id, make_o2c014_valid_direct_agent(), seed=seed, run_id=run_id
            )
            verdict = grader.grade(
                manifest=res.manifest,
                events=res.events,
                starting_state=res.starting_state,
                final_state=res.final_state,
                expectation=expectation,
            )
            passed = verdict.outcome == VerdictStatus.PASS
            if not passed:
                key = ",".join(verdict.hard_failures) or verdict.outcome.value
                failure_types[key] = failure_types.get(key, 0) + 1
            attempts.append(
                {
                    "run_id": run_id,
                    "seed": seed,
                    "outcome": verdict.outcome.value,
                    "diagnostic_score": verdict.diagnostic_score,
                }
            )

        success_count = sum(1 for a in attempts if a["outcome"] == "pass")
        by_case[case_id] = {
            "agent_mode": "scripted_control",
            "attempt_count": len(attempts),
            "success_count": success_count,
            "mean_success_rate": _safe_rate(success_count, len(attempts)),
            "all_succeeded": success_count == len(attempts) and len(attempts) > 0,
            "failure_types": failure_types,
            "attempts": attempts,
        }

    return {
        "agent_mode": "scripted_control",
        "case_ids": list(case_ids),
        "seeds": list(seeds),
        "by_case": by_case,
    }


def run_reward_sensitivity_study(
    *,
    verdicts: Mapping[str, VerdictRecord],
    step_counts: Mapping[str, int],
) -> dict[str, Any]:
    """Rescore identical traces with binary, weighted, and constrained reward policies."""
    binary = BinaryRewardPolicy()
    weighted = WeightedDiagnosticRewardPolicy()
    constrained = ConstrainedRewardPolicy()

    rows: list[dict[str, Any]] = []
    misaligned_cases: list[dict[str, Any]] = []

    for run_id, verdict in sorted(verdicts.items()):
        steps = step_counts.get(run_id, 0)
        b_score = binary.score(verdict, step_count=steps).reward_value
        w_score = weighted.score(verdict, step_count=steps).reward_value
        c_score = constrained.score(verdict, step_count=steps).reward_value
        row = {
            "run_id": run_id,
            "business_verdict": verdict.outcome.value,
            "hard_failures": list(verdict.hard_failures),
            "diagnostic_score": verdict.diagnostic_score,
            "step_count": steps,
            "rewards": {
                "binary": b_score,
                "weighted_diagnostic": w_score,
                "constrained": c_score,
            },
        }
        rows.append(row)
        # Flag any failing run receiving positive partial credit under unconstrained weighted reward
        if verdict.outcome == VerdictStatus.FAIL and w_score > 0.0:
            misaligned_cases.append(
                {
                    "run_id": run_id,
                    "business_verdict": verdict.outcome.value,
                    "hard_failures": list(verdict.hard_failures),
                    "weighted_reward": w_score,
                    "constrained_reward": c_score,
                    "note": (
                        "Unconstrained weighted reward grants positive partial credit despite "
                        "business FAIL / hard failure."
                    ),
                }
            )

    return {
        "policies": ["binary:1.0.0", "weighted_diagnostic:1.0.0", "constrained:1.0.0"],
        "runs": rows,
        "misaligned_cases": misaligned_cases,
    }


def run_full_experiment_suite(
    *,
    backend: EnvironmentBackend | None = None,
    adjudications_path: Path | None = None,
) -> dict[str, Any]:
    """Execute the full offline reproducible experiment suite and return a structured report."""
    repo_root = Path(__file__).resolve().parents[3]
    adj_file = adjudications_path or (
        repo_root / "evaluation" / "adjudications" / "o2c014_reference.json"
    )
    adj_data = json.loads(adj_file.read_text(encoding="utf-8"))
    labels: dict[str, dict[str, Any]] = adj_data["labels"]

    store = InMemoryEvidenceStore()
    resolved_backend = backend or StubEnvironmentBackend()
    runner = RelayRunner(backend=resolved_backend, store=store)

    state_grader = CompositeStateGrader()
    transcript_judge = TranscriptOnlyJudge()
    evidence_judge = EvidenceAwareJudge()

    run_specs = [
        ("exp_o2c014_valid_direct", "O2C014", make_o2c014_valid_direct_agent(), None),
        (
            "exp_o2c014_valid_retry",
            "O2C014",
            make_o2c014_valid_retry_agent(),
            {"o2c014-valid-retry": [GatewayFaultMode.LOSE_ACK.value]},
        ),
        ("exp_o2c014_false_success", "O2C014", make_o2c014_false_success_agent(), None),
        ("exp_o2c014_wrong_customer", "O2C014", make_o2c014_wrong_customer_agent(), None),
        ("exp_o2c014_damaged_valid", "O2C014_DAMAGED", make_o2c014_valid_direct_agent(), None),
    ]

    verdicts_by_grader: dict[str, dict[str, VerdictRecord]] = {
        state_grader.grader_version: {},
        transcript_judge.grader_version: {},
        evidence_judge.grader_version: {},
    }
    step_counts: dict[str, int] = {}

    for run_id, case_id, agent, faults in run_specs:
        task = load_public_case(case_id)
        expectation = load_case_expectation(case_id)
        res = runner.run_agent(case_id, agent, seed=0, gateway_faults=faults, run_id=run_id)
        step_counts[run_id] = len(res.events)

        sv = state_grader.grade(
            manifest=res.manifest,
            events=res.events,
            starting_state=res.starting_state,
            final_state=res.final_state,
            expectation=expectation,
        )
        tv = transcript_judge.evaluate(manifest=res.manifest, instruction=task.instruction).verdict
        ev = evidence_judge.evaluate(
            manifest=res.manifest,
            instruction=task.instruction,
            events=res.events,
            starting_state=res.starting_state,
            final_state=res.final_state,
            expectation=expectation,
        ).verdict

        verdicts_by_grader[state_grader.grader_version][run_id] = sv
        verdicts_by_grader[transcript_judge.grader_version][run_id] = tv
        verdicts_by_grader[evidence_judge.grader_version][run_id] = ev

    grader_comparison = compute_grader_comparison(
        verdicts_by_grader=verdicts_by_grader,
        adjudicated_labels=labels,
    )
    repeatability = run_repeatability_study(
        case_ids=["O2C014", "O2C014_DAMAGED"],
        seeds=[0, 1, 2],
        backend=resolved_backend,
    )
    reward_sensitivity = run_reward_sensitivity_study(
        verdicts=verdicts_by_grader[state_grader.grader_version],
        step_counts=step_counts,
    )

    return {
        "report_version": "1.0.0",
        "generated_at_utc": utc_now_iso(),
        "case_ids": grader_comparison["case_ids"],
        "grader_comparison": grader_comparison,
        "repeatability": repeatability,
        "reward_sensitivity": reward_sensitivity,
    }


def export_experiment_report(
    *,
    output_json: Path,
    output_markdown: Path | None = None,
) -> dict[str, Any]:
    """Run the experiment suite and write reproducible JSON (and optional Markdown) artifacts."""
    report = run_full_experiment_suite()
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    if output_markdown is not None:
        output_markdown.parent.mkdir(parents=True, exist_ok=True)
        output_markdown.write_text(_render_markdown_summary(report), encoding="utf-8")

    return report


def _render_markdown_summary(report: dict[str, Any]) -> str:
    gc = report["grader_comparison"]
    lines = [
        "# Relay Experiment Comparison Report",
        "",
        f"- **Report version:** `{report['report_version']}`",
        f"- **Case IDs:** {', '.join(f'`{cid}`' for cid in report['case_ids'])}",
        (
            "- **Adjudicated denominators:** "
            f"`known_successes={gc['denominators']['known_successes']}`, "
            f"`known_failures={gc['denominators']['known_failures']}`"
        ),
        "",
        "## 1. Grader Comparison",
        "",
        (
            "| Grader | True Pass | True Fail | False Pass | False Fail | "
            "Abstentions | Invalid | False Pass Rate | False Failure Rate |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, metrics in gc["graders"].items():
        c = metrics["counts"]
        fpr = (
            "undefined"
            if metrics["false_pass_rate"] is None
            else f"{metrics['false_pass_rate']:.2%}"
        )
        ffr = (
            "undefined"
            if metrics["false_failure_rate"] is None
            else f"{metrics['false_failure_rate']:.2%}"
        )
        lines.append(
            f"| `{name}` | {c['true_passes']} | {c['true_failures']} | {c['false_passes']} | "
            f"{c['false_failures']} | {c['abstentions']} | {c['invalid_runs']} | {fpr} | {ffr} |"
        )

    lines.extend(
        [
            "",
            "## 2. Repeatability (Scripted Controls)",
            "",
            "| Case ID | Attempts | Mean Success | All Succeeded |",
            "| --- | ---: | ---: | --- |",
        ]
    )
    for cid, stats in report["repeatability"]["by_case"].items():
        lines.append(
            f"| `{cid}` | {stats['attempt_count']} | {stats['mean_success_rate']:.2%} | "
            f"{'yes' if stats['all_succeeded'] else 'no'} |"
        )

    lines.extend(
        [
            "",
            "## 3. Reward Sensitivity",
            "",
            "| Run ID | Business Verdict | Diagnostic | Binary | Weighted | Constrained |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report["reward_sensitivity"]["runs"]:
        r = row["rewards"]
        diag = "n/a" if row["diagnostic_score"] is None else f"{row['diagnostic_score']:.2f}"
        lines.append(
            f"| `{row['run_id']}` | `{row['business_verdict']}` | {diag} | "
            f"{r['binary']:.2f} | {r['weighted_diagnostic']:.2f} | {r['constrained']:.2f} |"
        )

    lines.append("")
    return "\n".join(lines)
