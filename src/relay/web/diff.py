"""Row-level before/after commerce state comparison for the trace inspector."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from relay.contracts.scenario import WorldState
from relay.contracts.snapshot import strip_volatile


@dataclass(frozen=True, slots=True)
class RowDiff:
    table: str
    record_id: str
    record_key: str
    change_type: str  # "unchanged" | "modified" | "added" | "removed"
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    changed_fields: list[str]


_TABLE_SPECS: list[tuple[str, str]] = [
    ("orders", "order_id"),
    ("order_lines", "line_id"),
    ("payments", "payment_id"),
    ("refunds", "refund_id"),
    ("products", "sku"),
    ("stock_movements", "movement_id"),
    ("credit_notes", "credit_note_id"),
    ("returns", "return_id"),
    ("audit_events", "audit_id"),
]


def compute_state_diffs(
    starting_state: WorldState,
    final_state: WorldState | None,
) -> dict[str, list[RowDiff]]:
    """Compute structured before/after row comparisons grouped by commerce table."""
    before_dump = strip_volatile(starting_state)
    after_dump = strip_volatile(final_state) if final_state is not None else before_dump
    result: dict[str, list[RowDiff]] = {}

    for table, pk_field in _TABLE_SPECS:
        before_rows = {row[pk_field]: row for row in before_dump.get(table, [])}
        after_rows = {row[pk_field]: row for row in after_dump.get(table, [])}
        all_ids = sorted(set(before_rows) | set(after_rows))
        diffs: list[RowDiff] = []

        for record_id in all_ids:
            b = before_rows.get(record_id)
            a = after_rows.get(record_id)
            if b is None and a is not None:
                change_type = "added"
                changed = sorted(a.keys())
            elif a is None and b is not None:
                change_type = "removed"
                changed = sorted(b.keys())
            else:
                assert b is not None and a is not None
                changed = sorted(k for k in set(b) | set(a) if b.get(k) != a.get(k))
                change_type = "modified" if changed else "unchanged"
            diffs.append(
                RowDiff(
                    table=table,
                    record_id=record_id,
                    record_key=f"{table}:{record_id}",
                    change_type=change_type,
                    before=b,
                    after=a,
                    changed_fields=changed,
                )
            )
        if diffs:
            result[table] = diffs

    return result
