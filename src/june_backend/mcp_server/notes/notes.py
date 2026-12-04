from typing import Annotated
from uuid import UUID

from fastmcp import Context
from fastmcp.exceptions import ToolError
from pydantic import Field

from june_backend.redaction import has_secret
from june_backend.controllers import note as controller
from june_backend.mcp_server.core.args import changes
from june_backend.mcp_server.core.confirm import confirm_destructive
from june_backend.mcp_server.core.toolkit import Toolkit
from june_backend.schemas.note import Content, NoteCreate, NoteResponse, NoteUpdate, Tags

_SECRET_REFUSED = (
    "That looks like a password, card number, NIC or other secret, so it can't be kept through chat. "
    "The user can save it privately with /note in Telegram or on the Notes page in the June app."
)


def _no_secrets(content: str | None) -> None:
    """Secrets never go through the AI: redaction hides them from it anyway, and this keeps them out of notes."""
    if content and has_secret(content):
        raise ToolError(_SECRET_REFUSED)


NoteId = Annotated[UUID, Field(description="Id of the note, from list_notes or search_notes")]


def register(kit: Toolkit) -> None:
    @kit.read
    async def list_notes(
        pinned: bool | None = None, limit: Annotated[int, Field(ge=1, le=50)] = 20
    ) -> list[NoteResponse]:
        """List saved notes, most recently changed first. pinned=true lists only the pinned ones."""
        return await controller.list_notes(pinned, limit)

    @kit.read
    async def search_notes(
        query: Annotated[str, Field(min_length=1, max_length=200, description="Words to look for")],
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
    ) -> list[NoteResponse]:
        """Find notes that mention the words in the query. Try one or two key words, not a sentence."""
        return await controller.search_notes(query, limit)

    @kit.write
    async def save_note(content: Content, tags: Tags | None = None, pinned: bool = False) -> NoteResponse:
        """Save something the user asked to be remembered. Saving the same text again changes nothing."""
        _no_secrets(content)
        return await controller.create_note(NoteCreate(content=content, tags=tags or [], pinned=pinned))

    @kit.write
    async def update_note(
        note_id: NoteId, content: Content | None = None, tags: Tags | None = None, pinned: bool | None = None
    ) -> NoteResponse:
        """Change a note's text or tags, or pin it (pinned notes are always in front of the assistant)."""
        _no_secrets(content)
        data = NoteUpdate(**changes(content=content, tags=tags, pinned=pinned))
        return await controller.update_note(note_id, data)

    @kit.destructive
    async def delete_note(note_id: NoteId, ctx: Context) -> dict[str, str]:
        """Delete a note for good. Asks the user to confirm."""
        note = await controller.get_note(note_id)
        await confirm_destructive(ctx, f"Delete this note for good? \"{note.content[:200]}\"")
        await controller.delete_note(note_id)
        return {"status": "deleted", "id": str(note_id)}
