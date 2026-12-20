"""Command-line entrypoint for Relay."""

from __future__ import annotations

import argparse
import json
import sys

from relay.contracts.fixtures import list_public_cases, reset_fixture


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="relay", description="Relay evaluation harness CLI")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("list-cases", help="List available public cases")

    reset_parser = subparsers.add_parser("reset", help="Reset a case fixture and print snapshot")
    reset_parser.add_argument("case_id", help="Public case identifier (e.g. O2C014)")
    reset_parser.add_argument("--seed", type=int, default=0, help="Deterministic reset seed")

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

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
