"""Canonical snapshot hashing with volatile field exclusion."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

VOLATILE_FIELDS: frozenset[str] = frozenset(
    {
        "created_at_utc",
        "updated_at_utc",
        "timestamp_utc",
        "captured_at_utc",
        "run_id",
        "ephemeral_id",
    }
)


def strip_volatile(value: Any, *, volatile_fields: frozenset[str] = VOLATILE_FIELDS) -> Any:
    """Recursively remove volatile fields and normalize structures for hashing."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {
            str(key): strip_volatile(val, volatile_fields=volatile_fields)
            for key, val in sorted(value.items(), key=lambda item: str(item[0]))
            if str(key) not in volatile_fields
        }
    if isinstance(value, list):
        return [strip_volatile(item, volatile_fields=volatile_fields) for item in value]
    if isinstance(value, tuple):
        return [strip_volatile(item, volatile_fields=volatile_fields) for item in value]
    return value


def canonical_json(value: Any, *, volatile_fields: frozenset[str] = VOLATILE_FIELDS) -> str:
    """Serialize a state object to deterministic canonical JSON without volatile fields."""
    cleaned = strip_volatile(value, volatile_fields=volatile_fields)
    return json.dumps(cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def canonical_snapshot_hash(
    value: Any, *, volatile_fields: frozenset[str] = VOLATILE_FIELDS
) -> str:
    """Compute a deterministic SHA-256 hex digest of canonical world state."""
    payload = canonical_json(value, volatile_fields=volatile_fields).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
