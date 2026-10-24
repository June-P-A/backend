from typing import Any

from fastmcp.exceptions import ToolError


def changes(**fields: Any) -> dict[str, Any]:
    """The fields a tool call actually provided, for partial updates. Omitted fields stay unchanged."""
    provided = {name: value for name, value in fields.items() if value is not None}
    if not provided:
        raise ToolError("Provide at least one field to change.")
    return provided
