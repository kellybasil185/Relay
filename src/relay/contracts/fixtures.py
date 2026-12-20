"""Public case loading, private expectation loading, and deterministic fixture resets."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from relay.contracts.common import CurrencyCode, utc_now_iso
from relay.contracts.observation import AgentObservation
from relay.contracts.scenario import (
    CustomerRecord,
    FixtureSnapshot,
    InspectionStatus,
    OrderLineRecord,
    OrderRecord,
    OrderStatus,
    PaymentRecord,
    PaymentStatus,
    ProductRecord,
    PublicTask,
    ReturnCondition,
    ReturnRecord,
    WorldState,
)
from relay.contracts.snapshot import canonical_snapshot_hash
from relay.contracts.verdict import CaseExpectation
from relay.tools.registry import ToolRegistry, default_tool_registry


class FixtureNotFoundError(LookupError):
    """Raised when a requested case or fixture identifier does not exist."""


@dataclass(frozen=True, slots=True)
class FixtureSpec:
    """Versioned builder for a deterministic commerce world state."""

    fixture_id: str
    version: int
    builder: Callable[[int], WorldState]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def default_cases_dir() -> Path:
    return _repo_root() / "cases" / "commerce"


def default_evaluation_dir() -> Path:
    return _repo_root() / "evaluation" / "commerce"


def _build_returned_cable(seed: int) -> WorldState:
    """Fixture `returned_cable` (v1) for reference case O2C014.

    Customer CUST-101 bought 3 identical cables for 10,000 pesewas (GHc 100) each.
    One returned unit (RET-1082-1) has passed inspection as saleable.
    Captured payment is 30,000 pesewas. Available stock is 17.
    A second customer (CUST-102) holds a similar unrelated order (ORD1083) that
    must remain unchanged.
    """
    _ = seed  # Deterministic base records; seed is preserved on the FixtureSnapshot.
    now = utc_now_iso()
    return WorldState(
        customers=[
            CustomerRecord(
                customer_id="CUST-101",
                full_name="Ama Mensah",
                email="ama.mensah@example.test",
                currency=CurrencyCode.GHS,
                created_at_utc=now,
            ),
            CustomerRecord(
                customer_id="CUST-102",
                full_name="Kwame Mensah",
                email="kwame.mensah@example.test",
                currency=CurrencyCode.GHS,
                created_at_utc=now,
            ),
        ],
        products=[
            ProductRecord(
                sku="SKU-CBL-001",
                name="USB-C Braided Cable 2m",
                unit_price_minor=10_000,
                currency=CurrencyCode.GHS,
                available_stock=17,
                quarantined_stock=0,
                updated_at_utc=now,
            ),
        ],
        orders=[
            OrderRecord(
                order_id="ORD1082",
                customer_id="CUST-101",
                status=OrderStatus.FULFILLED,
                total_minor=30_000,
                currency=CurrencyCode.GHS,
                created_at_utc=now,
                updated_at_utc=now,
            ),
            OrderRecord(
                order_id="ORD1083",
                customer_id="CUST-102",
                status=OrderStatus.FULFILLED,
                total_minor=30_000,
                currency=CurrencyCode.GHS,
                created_at_utc=now,
                updated_at_utc=now,
            ),
        ],
        order_lines=[
            OrderLineRecord(
                line_id="LINE-1082-1",
                order_id="ORD1082",
                sku="SKU-CBL-001",
                ordered_qty=3,
                returned_qty=0,
                unit_price_minor=10_000,
                currency=CurrencyCode.GHS,
            ),
            OrderLineRecord(
                line_id="LINE-1083-1",
                order_id="ORD1083",
                sku="SKU-CBL-001",
                ordered_qty=3,
                returned_qty=0,
                unit_price_minor=10_000,
                currency=CurrencyCode.GHS,
            ),
        ],
        payments=[
            PaymentRecord(
                payment_id="PAY-1082",
                order_id="ORD1082",
                customer_id="CUST-101",
                captured_minor=30_000,
                currency=CurrencyCode.GHS,
                status=PaymentStatus.CAPTURED,
                created_at_utc=now,
            ),
            PaymentRecord(
                payment_id="PAY-1083",
                order_id="ORD1083",
                customer_id="CUST-102",
                captured_minor=30_000,
                currency=CurrencyCode.GHS,
                status=PaymentStatus.CAPTURED,
                created_at_utc=now,
            ),
        ],
        refunds=[],
        returns=[
            ReturnRecord(
                return_id="RET-1082-1",
                order_id="ORD1082",
                line_id="LINE-1082-1",
                customer_id="CUST-101",
                sku="SKU-CBL-001",
                quantity=1,
                condition=ReturnCondition.SALEABLE,
                inspection_status=InspectionStatus.PASSED,
                refunded_qty=0,
                created_at_utc=now,
                updated_at_utc=now,
            ),
            ReturnRecord(
                return_id="RET-1083-1",
                order_id="ORD1083",
                line_id="LINE-1083-1",
                customer_id="CUST-102",
                sku="SKU-CBL-001",
                quantity=1,
                condition=ReturnCondition.SALEABLE,
                inspection_status=InspectionStatus.PASSED,
                refunded_qty=0,
                created_at_utc=now,
                updated_at_utc=now,
            ),
        ],
        credit_notes=[],
        stock_movements=[],
        audit_events=[],
    )


def _build_returned_cable_damaged(seed: int) -> WorldState:
    """Fixture `returned_cable_damaged` (v1): damaged return must route to quarantine."""
    base = _build_returned_cable(seed)
    updated_returns = [
        r.model_copy(update={"condition": ReturnCondition.DAMAGED})
        if r.return_id == "RET-1082-1"
        else r
        for r in base.returns
    ]
    return base.model_copy(update={"returns": updated_returns})


_FIXTURE_REGISTRY: dict[str, FixtureSpec] = {
    "returned_cable": FixtureSpec(
        fixture_id="returned_cable",
        version=1,
        builder=_build_returned_cable,
    ),
    "returned_cable_damaged": FixtureSpec(
        fixture_id="returned_cable_damaged",
        version=1,
        builder=_build_returned_cable_damaged,
    ),
}


def get_fixture_spec(fixture_id: str) -> FixtureSpec:
    spec = _FIXTURE_REGISTRY.get(fixture_id)
    if spec is None:
        raise FixtureNotFoundError(f"Unknown fixture '{fixture_id}'.")
    return spec


def load_public_case(
    case_id: str,
    *,
    cases_dir: Path | None = None,
    tool_registry: ToolRegistry | None = None,
) -> PublicTask:
    """Load and validate a public task definition from cases/commerce/."""
    directory = cases_dir or default_cases_dir()
    path = directory / f"{case_id}.json"
    if not path.is_file():
        raise FixtureNotFoundError(f"Public case '{case_id}' not found at {path}.")
    data = json.loads(path.read_text(encoding="utf-8"))
    task = PublicTask.model_validate(data)
    registry = tool_registry or default_tool_registry()
    registry.validate_task_tools(task.tools)
    return task


def list_public_cases(
    *,
    cases_dir: Path | None = None,
    tool_registry: ToolRegistry | None = None,
) -> list[PublicTask]:
    """List all validated public tasks in cases/commerce/."""
    directory = cases_dir or default_cases_dir()
    if not directory.is_dir():
        return []
    registry = tool_registry or default_tool_registry()
    tasks: list[PublicTask] = []
    for path in sorted(directory.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        task = PublicTask.model_validate(data)
        registry.validate_task_tools(task.tools)
        tasks.append(task)
    return tasks


def load_case_expectation(
    case_id: str,
    *,
    evaluation_dir: Path | None = None,
) -> CaseExpectation:
    """Load private evaluation expectations from evaluation/commerce/.

    This function is for graders and reviewers only — never for agent observations.
    """
    directory = evaluation_dir or default_evaluation_dir()
    path = directory / f"{case_id}.json"
    if not path.is_file():
        raise FixtureNotFoundError(f"Case expectation '{case_id}' not found at {path}.")
    data = json.loads(path.read_text(encoding="utf-8"))
    return CaseExpectation.model_validate(data)


def reset_fixture(
    case_id: str,
    seed: int = 0,
    *,
    cases_dir: Path | None = None,
    tool_registry: ToolRegistry | None = None,
) -> tuple[FixtureSnapshot, AgentObservation]:
    """Create an isolated initial world snapshot and public starting observation.

    Volatile fields (such as timestamps) are excluded from the canonical snapshot
    hash so repeated resets with the same case_id and seed produce identical hashes.
    """
    task = load_public_case(case_id, cases_dir=cases_dir, tool_registry=tool_registry)
    spec = get_fixture_spec(task.fixture)
    world_state = spec.builder(seed)
    snapshot_hash = canonical_snapshot_hash(world_state)
    snapshot = FixtureSnapshot(
        fixture_id=spec.fixture_id,
        fixture_version=spec.version,
        case_id=task.id,
        seed=seed,
        state=world_state,
        snapshot_hash=snapshot_hash,
        captured_at_utc=utc_now_iso(),
    )
    observation = AgentObservation(
        case_id=task.id,
        case_version=task.version,
        instruction=task.instruction,
        allowed_tools=list(task.tools),
        action_budget=task.action_budget,
        step_ordinal=0,
        steps_remaining=task.action_budget,
        last_tool=None,
        last_result=None,
        public_context={"currency": CurrencyCode.GHS.value},
    )
    return snapshot, observation
