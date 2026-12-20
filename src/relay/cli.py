"""Command-line entrypoint for Relay."""

from __future__ import annotations

import argparse
import json
import sys

from relay.contracts.fixtures import list_public_cases, reset_fixture
from relay.engine import PostgresCommerceBackend, RelayRunner
from relay.storage import PostgresEvidenceStore, default_database_url


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="relay", description="Relay evaluation harness CLI")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("list-cases", help="List available public cases")

    reset_parser = subparsers.add_parser("reset", help="Reset a case fixture and print snapshot")
    reset_parser.add_argument("case_id", help="Public case identifier (e.g. O2C014)")
    reset_parser.add_argument("--seed", type=int, default=0, help="Deterministic reset seed")

    replay_parser = subparsers.add_parser("replay", help="Replay a recorded run from PostgreSQL")
    replay_parser.add_argument("run_id", help="Recorded run_id to replay")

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

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
