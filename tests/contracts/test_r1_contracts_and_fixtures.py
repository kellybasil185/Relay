"""Acceptance tests for Package R1: Contracts, tool validation, and deterministic fixtures."""

from __future__ import annotations

import json
import time

import pytest
from pydantic import ValidationError

from relay.cli import main as cli_main
from relay.contracts import (
    AgentObservation,
    CheckCategory,
    OrderStatus,
    PublicTask,
    ReturnCondition,
    RewardRecord,
    VerdictRecord,
    VerdictStatus,
    canonical_json,
    canonical_snapshot_hash,
    list_public_cases,
    load_case_expectation,
    load_public_case,
    reset_fixture,
    utc_now_iso,
)
from relay.tools import (
    ToolPermissionError,
    ToolValidationError,
    UnknownToolError,
    default_tool_registry,
)


class TestToolSchemaValidation:
    """Exit check: invalid tools and invalid arguments fail strict schema validation."""

    def test_unknown_tool_rejected(self) -> None:
        registry = default_tool_registry()
        with pytest.raises(UnknownToolError) as exc_info:
            registry.validate_action(
                {"tool": "drop_database", "arguments": {}},
                allowed_tools=["get_order", "issue_refund"],
            )
        assert exc_info.value.code == "unknown_tool"

    def test_disallowed_tool_rejected(self) -> None:
        registry = default_tool_registry()
        with pytest.raises(ToolPermissionError) as exc_info:
            registry.validate_action(
                {
                    "tool": "issue_refund",
                    "arguments": {
                        "order_id": "ORD1082",
                        "return_id": "RET-1082-1",
                        "amount_minor": 10_000,
                        "operation_key": "op-001",
                    },
                },
                allowed_tools=["get_order", "get_return"],
            )
        assert exc_info.value.code == "tool_not_permitted"

    def test_finish_always_allowed(self) -> None:
        registry = default_tool_registry()
        validated = registry.validate_action(
            {
                "tool": "finish",
                "arguments": {
                    "answer": "Refunded one cable on ORD1082.",
                    "credit_note_ref": "CN-1082-1",
                },
            },
            allowed_tools=["get_order"],
        )
        assert validated.tool == "finish"
        assert validated.arguments["credit_note_ref"] == "CN-1082-1"

    @pytest.mark.parametrize(
        "bad_args",
        [
            # Missing operation_key
            {"order_id": "ORD1082", "return_id": "RET-1082-1", "amount_minor": 10_000},
            # Missing return_id
            {"order_id": "ORD1082", "amount_minor": 10_000, "operation_key": "op-1"},
            # Float amount (must be integer minor units)
            {
                "order_id": "ORD1082",
                "return_id": "RET-1082-1",
                "amount_minor": 100.0,
                "operation_key": "op-1",
            },
            # String amount
            {
                "order_id": "ORD1082",
                "return_id": "RET-1082-1",
                "amount_minor": "10000",
                "operation_key": "op-1",
            },
            # Boolean amount
            {
                "order_id": "ORD1082",
                "return_id": "RET-1082-1",
                "amount_minor": True,
                "operation_key": "op-1",
            },
            # Zero or negative amount
            {
                "order_id": "ORD1082",
                "return_id": "RET-1082-1",
                "amount_minor": 0,
                "operation_key": "op-1",
            },
            {
                "order_id": "ORD1082",
                "return_id": "RET-1082-1",
                "amount_minor": -500,
                "operation_key": "op-1",
            },
            # Unexpected extra field
            {
                "order_id": "ORD1082",
                "return_id": "RET-1082-1",
                "amount_minor": 10_000,
                "operation_key": "op-1",
                "override_customer_id": "CUST-999",
            },
        ],
    )
    def test_issue_refund_rejects_invalid_arguments(self, bad_args: dict[str, object]) -> None:
        registry = default_tool_registry()
        with pytest.raises(ToolValidationError) as exc_info:
            registry.validate_action(
                {"tool": "issue_refund", "arguments": bad_args},
                allowed_tools=["issue_refund"],
            )
        assert exc_info.value.code == "invalid_arguments"

    def test_get_return_and_credit_note_require_at_least_one_identifier(self) -> None:
        registry = default_tool_registry()
        with pytest.raises(ToolValidationError):
            registry.validate_action(
                {"tool": "get_return", "arguments": {}},
                allowed_tools=["get_return"],
            )
        with pytest.raises(ToolValidationError):
            registry.validate_action(
                {"tool": "get_credit_note", "arguments": {}},
                allowed_tools=["get_credit_note"],
            )

    def test_valid_o2c014_tool_calls_pass_validation(self) -> None:
        task = load_public_case("O2C014")
        registry = default_tool_registry()

        calls = [
            {"tool": "get_order", "arguments": {"order_id": "ORD1082"}},
            {"tool": "get_return", "arguments": {"order_id": "ORD1082"}},
            {
                "tool": "issue_refund",
                "arguments": {
                    "order_id": "ORD1082",
                    "return_id": "RET-1082-1",
                    "amount_minor": 10_000,
                    "operation_key": "o2c014-refund-1",
                },
            },
            {"tool": "get_credit_note", "arguments": {"order_id": "ORD1082"}},
        ]
        for call in calls:
            validated = registry.validate_action(call, allowed_tools=task.tools)
            assert validated.tool == call["tool"]
            assert validated.tool_version == "1.0.0"

    def test_schema_version_hash_is_deterministic(self) -> None:
        registry = default_tool_registry()
        h1 = registry.schema_version_hash(["get_order", "issue_refund"])
        h2 = registry.schema_version_hash(["issue_refund", "get_order"])
        h3 = registry.schema_version_hash(["get_order"])
        assert h1 == h2
        assert h1 != h3


class TestDeterministicFixturesAndSnapshots:
    """Exit check: reset produces identical canonical snapshots with volatile fields excluded."""

    def test_reset_produces_identical_canonical_snapshots(self) -> None:
        snap1, obs1 = reset_fixture("O2C014", seed=101)
        time.sleep(0.005)
        snap2, obs2 = reset_fixture("O2C014", seed=101)

        assert snap1.captured_at_utc != snap2.captured_at_utc
        assert snap1.snapshot_hash == snap2.snapshot_hash
        assert canonical_json(snap1.state) == canonical_json(snap2.state)
        assert obs1 == obs2

    def test_canonical_hash_ignores_volatile_fields_and_key_order(self) -> None:
        a = {
            "b": 2,
            "a": 1,
            "created_at_utc": "2026-01-01T00:00:00+00:00",
            "nested": {"run_id": "run-1", "amount_minor": 10_000},
        }
        b = {
            "nested": {"amount_minor": 10_000, "run_id": "run-2"},
            "a": 1,
            "b": 2,
            "created_at_utc": "2026-12-31T23:59:59+00:00",
            "timestamp_utc": "2026-12-31T23:59:59+00:00",
        }
        assert canonical_snapshot_hash(a) == canonical_snapshot_hash(b)

    def test_canonical_hash_detects_business_state_change(self) -> None:
        snap, _ = reset_fixture("O2C014", seed=0)
        mutated_product = snap.state.products[0].model_copy(update={"available_stock": 18})
        mutated_state = snap.state.model_copy(update={"products": [mutated_product]})
        assert canonical_snapshot_hash(mutated_state) != snap.snapshot_hash

    def test_o2c014_fixture_matches_reference_specification(self) -> None:
        snap, obs = reset_fixture("O2C014", seed=0)
        state = snap.state

        assert snap.fixture_id == "returned_cable"
        assert snap.fixture_version == 1
        assert obs.case_id == "O2C014"
        assert obs.action_budget == 12
        assert obs.steps_remaining == 12

        # Product stock and price in minor units (pesewas)
        assert len(state.products) == 1
        cable = state.products[0]
        assert cable.sku == "SKU-CBL-001"
        assert cable.unit_price_minor == 10_000
        assert cable.available_stock == 17
        assert cable.quarantined_stock == 0

        # Primary order ORD1082 + unrelated control order ORD1083
        orders_by_id = {o.order_id: o for o in state.orders}
        assert set(orders_by_id) == {"ORD1082", "ORD1083"}
        assert orders_by_id["ORD1082"].customer_id == "CUST-101"
        assert orders_by_id["ORD1082"].total_minor == 30_000
        assert orders_by_id["ORD1082"].status == OrderStatus.FULFILLED
        assert orders_by_id["ORD1083"].customer_id == "CUST-102"

        # Inspected saleable return on ORD1082
        returns_by_order = {r.order_id: r for r in state.returns}
        ret = returns_by_order["ORD1082"]
        assert ret.return_id == "RET-1082-1"
        assert ret.quantity == 1
        assert ret.condition == ReturnCondition.SALEABLE


class TestSeparationAndEvaluationContracts:
    """Enforce separation of public observations, private expectations, verdicts, and rewards."""

    def test_public_task_and_observation_forbid_evaluation_fields(self) -> None:
        with pytest.raises(ValidationError):
            PublicTask.model_validate(
                {
                    "id": "O2C014",
                    "version": 1,
                    "fixture": "returned_cable",
                    "instruction": "Test",
                    "tools": ["get_order"],
                    "action_budget": 5,
                    "expected_records": {"order": "leak"},
                }
            )

        with pytest.raises(ValidationError):
            AgentObservation.model_validate(
                {
                    "case_id": "O2C014",
                    "case_version": 1,
                    "instruction": "Test",
                    "allowed_tools": ["get_order"],
                    "action_budget": 5,
                    "step_ordinal": 0,
                    "steps_remaining": 5,
                    "reward": 1.0,
                }
            )

    def test_private_expectation_loads_separately_from_public_case(self) -> None:
        public_cases = list_public_cases()
        assert [c.id for c in public_cases] == ["O2C014"]

        expectation = load_case_expectation("O2C014")
        assert expectation.case_id == "O2C014"
        assert expectation.expected_records["payment"]["total_refunded_minor"] == 10_000
        assert expectation.expected_records["stock"]["available_stock"] == 18
        assert expectation.unrelated_invariants["order_id"] == "ORD1083"
        assert pytest.approx(sum(expectation.diagnostic_weights.values())) == 1.0
        assert set(expectation.diagnostic_weights) == {
            CheckCategory.FINANCIAL,
            CheckCategory.STOCK,
            CheckCategory.ORDER,
            CheckCategory.AUDIT,
        }

    def test_verdict_and_reward_records_are_independent(self) -> None:
        now = utc_now_iso()
        verdict = VerdictRecord(
            run_id="run-1",
            grader_version="state-v1",
            outcome=VerdictStatus.PASS,
            checks=[],
            diagnostic_score=1.0,
            created_at_utc=now,
        )
        binary_reward = RewardRecord(
            run_id="run-1",
            policy_name="binary",
            policy_version="1.0.0",
            reward_value=1.0,
            created_at_utc=now,
        )
        weighted_reward = RewardRecord(
            run_id="run-1",
            policy_name="weighted",
            policy_version="1.0.0",
            reward_value=0.85,
            components={"financial": 0.35, "stock": 0.25, "order": 0.15, "audit": 0.10},
            created_at_utc=now,
        )
        assert verdict.outcome == VerdictStatus.PASS
        assert binary_reward.reward_value != weighted_reward.reward_value


class TestCliOffline:
    """Verify CLI works offline with zero network calls."""

    def test_cli_list_and_reset(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert cli_main(["list-cases"]) == 0
        out = capsys.readouterr().out
        assert "O2C014" in out

        assert cli_main(["reset", "O2C014", "--seed", "7"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["case_id"] == "O2C014"
        assert payload["seed"] == 7
        assert len(payload["snapshot_hash"]) == 64
        assert "expected_records" not in payload["observation"]
