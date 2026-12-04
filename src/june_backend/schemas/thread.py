from datetime import datetime
from typing import Annotated

from pydantic import StringConstraints

from june_backend.schemas.common import ResponseModel

# The chat id the client generates. It is also the key of the agent's saved conversation, so keep it plain.
ThreadId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,100}$")]


class ThreadResponse(ResponseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime
