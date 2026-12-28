from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

LibraryKind = Literal["plugin", "preset", "sample"]


@dataclass(frozen=True, slots=True)
class LibraryItem:
    item_id: str
    kind: LibraryKind
    name: str
    path: str | None
    plugin: str | None
    category: str | None
    description: str
    modified_ns: int | None = None
    size_bytes: int | None = None

    @property
    def search_text(self) -> str:
        return " ".join(
            value for value in (
                self.name,
                self.plugin,
                self.category,
                self.description,
            )
            if value
        )
