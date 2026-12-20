"""Shared contract primitives for Relay."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr


class RelayModel(BaseModel):
    """Base schema that forbids unknown fields and strips unsafe drift."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# Monetary amounts are strictly integer minor units (e.g. pesewas for GHS).
MinorUnits = Annotated[StrictInt, Field(ge=0)]
PositiveMinorUnits = Annotated[StrictInt, Field(gt=0)]
NonNegativeQty = Annotated[StrictInt, Field(ge=0)]
PositiveQty = Annotated[StrictInt, Field(gt=0)]
NonEmptyStr = Annotated[StrictStr, Field(min_length=1)]


class CurrencyCode(StrEnum):
    GHS = "GHS"
    USD = "USD"
    GBP = "GBP"
    EUR = "EUR"


class RecordRef(RelayModel):
    """Pointer to a specific business or audit record."""

    table: NonEmptyStr
    record_id: NonEmptyStr


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(UTC).isoformat()
