import re

from june_backend.models.note import Note
from june_backend.repositories.base import BaseRepository


def _anywhere(text: str) -> dict[str, str]:
    return {"$regex": re.escape(text), "$options": "i"}


class NoteRepository(BaseRepository[Note]):
    model = Note

    async def recent(self, pinned: bool | None, limit: int) -> list[Note]:
        conditions = [] if pinned is None else [Note.pinned == pinned]
        return await Note.find_many(*conditions).sort("-updated_at").limit(limit).to_list()

    async def same_content(self, content: str) -> Note | None:
        """A note with exactly this text, ignoring case, so saving the same thing twice adds nothing."""
        return await Note.find_one({"content": {"$regex": f"^{re.escape(content)}$", "$options": "i"}})

    async def search(self, query: str, limit: int) -> list[Note]:
        """Notes about the words in `query` (whole words, as the text index knows them), else containing it."""
        found = await Note.find({"$text": {"$search": query}}).limit(limit).to_list()
        if not found:
            found = await Note.find({"$or": [{"content": _anywhere(query)}, {"tags": _anywhere(query)}]}).limit(limit).to_list()
        return sorted(found, key=lambda note: note.updated_at, reverse=True)
