from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from june_backend.exceptions import BusinessRuleError
from june_backend.schemas.common import PatchModel


class _Activatable(Protocol):
    is_active: bool


def build[T: BaseModel](model: type[T], data: dict[str, Any]) -> T:
    """Validate `data` into `model`, reporting model-level rule violations as business-rule errors."""
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        messages = (error["msg"].removeprefix("Value error, ") for error in exc.errors())
        raise BusinessRuleError("; ".join(messages)) from exc


def patched[T: BaseModel](document: T, patch: PatchModel) -> T:
    """Return a validated copy of `document` with the fields set in `patch` applied."""
    return build(type(document), {**document.model_dump(), **patch.model_dump(exclude_unset=True)})


def require_usable[T: _Activatable](
    entity: T | None, label: str, *, field: str, must_be_active: bool
) -> T:
    """Ensure a referenced entity exists and, if required, is still active."""
    if entity is None:
        raise BusinessRuleError(f"The selected {label} does not exist", field=field)
    if must_be_active and not entity.is_active:
        raise BusinessRuleError(f"The selected {label} is inactive", field=field)
    return entity
