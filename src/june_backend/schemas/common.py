from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, ClassVar, Self

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from june_backend import config

Money = Annotated[Decimal, Field(max_digits=14, decimal_places=2)]
PositiveMoney = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]

_EARLIEST_DATE = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_FUTURE = timedelta(days=366)


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


def _as_utc(value: datetime) -> datetime:
    """Treat naive datetimes as UTC so they can be compared with timezone-aware ones."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _check_business_date(value: datetime) -> datetime:
    """Keep dates within a sensible range."""
    value = _as_utc(value)
    if value < _EARLIEST_DATE:
        raise ValueError("Date must be on or after 1970-01-01")
    if value > datetime.now(UTC) + _MAX_FUTURE:
        raise ValueError("Date cannot be more than a year in the future")
    return value


def _local_to_utc(value: datetime) -> datetime:
    """A time without an offset means the user's own clock ("3pm"), not UTC."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=config.local_timezone())
    return value.astimezone(UTC)


# Free text that may be omitted; blank input is stored as null.
OptionalText = Annotated[Annotated[str, Field(max_length=500)] | None, BeforeValidator(_blank_to_none)]
BusinessDate = Annotated[datetime, AfterValidator(_check_business_date)]
UtcDateTime = Annotated[datetime, AfterValidator(_as_utc)]
# For times people or agents type in: read on the user's clock when no offset is given, always held in UTC.
LocalDateTime = Annotated[datetime, AfterValidator(_local_to_utc)]


class RequestModel(BaseModel):
    """Base for request bodies and query models: surrounding whitespace is stripped."""

    model_config = ConfigDict(str_strip_whitespace=True)


class DateRangeQuery(RequestModel):
    """Base for query models filtered by an optional, ordered date range."""

    model_config = ConfigDict(extra="forbid")

    date_from: UtcDateTime | None = None
    date_to: UtcDateTime | None = None

    @model_validator(mode="after")
    def _date_range_is_ordered(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must not be after date_to")
        return self


class ResponseModel(BaseModel):
    """Base for response bodies built from database documents."""

    model_config = ConfigDict(from_attributes=True)


class PatchModel(RequestModel):
    """Base for PATCH bodies.

    Unknown fields are rejected, and only the fields listed in `nullable_fields` may be set to
    null (everything else can be omitted but not cleared).
    """

    model_config = ConfigDict(extra="forbid")

    nullable_fields: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def _reject_null_for_required_fields(self) -> Self:
        for name in self.model_fields_set - self.nullable_fields:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be empty")
        return self


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int
