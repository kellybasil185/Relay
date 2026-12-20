"""Command-line entrypoint for Relay."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import uvicorn

from relay.contracts.fixtures import list_public_cases, reset_fixture
from relay.engine import PostgresCommerceBackend, RelayRunner
from relay.experiments import export_experiment_report, run_learning_comparison
from relay.storage import PostgresEvidenceStore, default_database_url
from relay.web import create_app, seed_postgres_demo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="relay", description="Relay evaluation harness CLI")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("list-cases", help="List available public cases")

    reset_parser = subparsers.add_parser("reset", help="Reset a case fixture and print snapshot")
    reset_parser.add_argument("case_id", help="Public case identifier (e.g. O2C014)")
    reset_parser.add_argument("--seed", type=int, default=0, help="Deterministic reset seed")

    replay_parser = subparsers.add_parser("replay", help="Replay a recorded run from PostgreSQL")
    replay_parser.add_argument("run_id", help="Recorded run_id to replay")

    demo_parser = subparsers.add_parser(
        "demo", help="Generate the four O2C014 reference attempts and start the inspector"
    )
    demo_parser.add_argument("--host", default="127.0.0.1")
    demo_parser.add_argument("--port", type=int, default=8000)
    demo_parser.add_argument(
        "--no-serve", action="store_true", help="Seed the 4 demo runs and exit without serving"
    )

    report_parser = subparsers.add_parser(
        "report", help="Run reproducible grader, reward, and tabular RL comparison experiments"
    )
    report_parser.add_argument(
        "--output-json",
        default="artifacts/comparison_report.json",
        help="Path to write JSON experiment report",
    )
    report_parser.add_argument(
        "--output-md",
        default="experiments/published_summary.md",
        help="Path to write Markdown summary report",
    )

    args = parser.parse_args(argv)
    if args.command == "list-cases":
        for task in list_public_cases():
            print(f"{task.id} (v{task.version}) fixture={task.fixture} budget={task.action_budget}")
        return 0
    if args.command == "reset":
        snapshot, observation = reset_fixture(args.case_id, seed=args.seed)
        payload = {
            "case_id": snapshot.case_id,
            "fixture_id": snapshot.fixture_id,
            "fixture_version": snapshot.fixture_version,
            "seed": snapshot.seed,
            "snapshot_hash": snapshot.snapshot_hash,
            "observation": observation.model_dump(mode="json"),
        }
        print(json.dumps(payload, indent=2))
        return 0
    if args.command == "replay":
        dsn = default_database_url()
        store = PostgresEvidenceStore(dsn)
        store.ensure_schema()
        runner = RelayRunner(backend=PostgresCommerceBackend(dsn=dsn), store=store)
        report = runner.replay(args.run_id)
        out = {
            "run_id": report.run_id,
            "case_id": report.case_id,
            "seed": report.seed,
            "matched": report.matched,
            "starting_snapshot_matched": report.starting_snapshot_matched,
            "steps_replayed": report.steps_replayed,
            "recorded_final_snapshot_hash": report.recorded_final_snapshot_hash,
            "replayed_final_snapshot_hash": report.replayed_final_snapshot_hash,
            "first_divergence": (
                {
                    "ordinal": report.first_divergence.ordinal,
                    "field": report.first_divergence.field,
                    "recorded_value": report.first_divergence.recorded_value,
                    "replayed_value": report.first_divergence.replayed_value,
                }
                if report.first_divergence
                else None
            ),
        }
        print(json.dumps(out, indent=2))
        return 0 if report.matched else 1
    if args.command == "demo":
        store, runner, run_ids = seed_postgres_demo()
        print("Generated O2C014 reference demo runs:")
        for rid in run_ids:
            print(f"  - {rid}")
        if args.no_serve:
            return 0
        print(f"Opening Relay Inspector at http://{args.host}:{args.port} (no credentials needed)")
        app = create_app(store=store, runner=runner)
        uvicorn.run(app, host=args.host, port=args.port)
        return 0
    if args.command == "report":
        report = export_experiment_report(
            output_json=Path(args.output_json),
            output_markdown=Path(args.output_md),
        )
        rl_result = run_learning_comparison()
        rl_path = Path(args.output_json).with_name("rl_inventory_report.json")
        rl_path.write_text(json.dumps(rl_result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "comparison_json": args.output_json,
                    "summary_markdown": args.output_md,
                    "rl_json": str(rl_path),
                    "case_ids": report["case_ids"],
                    "denominators": report["grader_comparison"]["denominators"],
                },
                indent=2,
            )
        )
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
