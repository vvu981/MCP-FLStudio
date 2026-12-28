"""Persistent, local SQLite index with optional local text embeddings."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import struct
import threading
from collections.abc import Generator, Iterable, Sequence
from contextlib import contextmanager
from pathlib import Path

from .models import LibraryItem

EMBEDDING_MODEL = "minishlab/potion-multilingual-128M"
_EMBEDDING_BATCH_SIZE = 64
_EMBEDDER = None
_EMBEDDER_LOCK = threading.Lock()


class LibraryDependencyMissing(RuntimeError):
    """Raised when semantic search is requested without its optional extra."""


class LibraryModelUnavailable(RuntimeError):
    """Raised when the local embedding model is not cached and downloads are off."""


def _cache_root() -> Path:
    configured = os.environ.get("FLSTUDIO_MCP_CACHE_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".flstudio-mcp"


def default_index_path() -> Path:
    configured = os.environ.get("FLSTUDIO_MCP_LIBRARY_DB")
    return Path(configured).expanduser() if configured else _cache_root() / "library.sqlite3"


def load_embedding_model(*, allow_download: bool = False):
    """Load FastEmbed lazily; never download a model unless explicitly allowed."""
    global _EMBEDDER
    with _EMBEDDER_LOCK:
        if _EMBEDDER is not None:
            return _EMBEDDER
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise LibraryDependencyMissing(
                "Install the optional semantic-search dependencies with "
                "`pip install -e '.[library-semantic]'`."
            ) from exc
        try:
            _EMBEDDER = TextEmbedding(
                model_name=EMBEDDING_MODEL,
                cache_dir=str(_cache_root() / "models"),
                local_files_only=not allow_download,
            )
        except ValueError as exc:
            if allow_download:
                raise
            raise LibraryModelUnavailable(
                f"The local embedding model {EMBEDDING_MODEL!r} is not cached. "
                "Retry indexing with allow_model_download=True to download it."
            ) from exc
        return _EMBEDDER


def _embed(encoder, texts: Sequence[str]) -> list[tuple[float, ...]]:
    vectors: list[tuple[float, ...]] = []
    for start in range(0, len(texts), _EMBEDDING_BATCH_SIZE):
        batch = texts[start:start + _EMBEDDING_BATCH_SIZE]
        vectors.extend(tuple(float(value) for value in vector) for vector in encoder.embed(batch))
    if len(vectors) != len(texts):
        raise RuntimeError("Embedding model returned a different number of vectors than inputs.")
    return vectors


def _pack_vector(vector: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack_vector(vector: bytes) -> tuple[float, ...]:
    if len(vector) % 4:
        raise ValueError("Stored library embedding has an invalid byte length.")
    return struct.unpack(f"<{len(vector) // 4}f", vector)


def _content_hash(item: LibraryItem) -> str:
    return hashlib.sha256(item.search_text.encode("utf-8")).hexdigest()


class LibraryIndex:
    """SQLite-backed catalog; the index stores metadata and vectors, not assets."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else default_index_path()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS library_items (
                item_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                path TEXT,
                plugin TEXT,
                category TEXT,
                description TEXT NOT NULL,
                search_text TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                modified_ns INTEGER,
                size_bytes INTEGER,
                embedding_model TEXT,
                embedding BLOB
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS library_items_kind ON library_items(kind)"
        )
        connection.commit()
        return connection

    @contextmanager
    def _open(self) -> Generator[sqlite3.Connection, None, None]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def index(
        self,
        items: Iterable[LibraryItem],
        *,
        encoder=None,
    ) -> dict:
        """Upsert current items, retaining unchanged vectors and removing stale rows."""
        current = list(items)
        vectors: dict[str, tuple[float, ...]] = {}

        with self._open() as connection:
            existing = {
                row["item_id"]: row
                for row in connection.execute(
                    "SELECT * FROM library_items"
                )
            }

            if encoder is not None:
                changed = [
                    item for item in current
                    if (row := existing.get(item.item_id)) is None
                    or row["content_hash"] != _content_hash(item)
                    or row["embedding_model"] != EMBEDDING_MODEL
                    or row["embedding"] is None
                ]
                encoded = _embed(encoder, [item.search_text for item in changed])
                vectors = {
                    item.item_id: vector for item, vector in zip(changed, encoded, strict=True)
                }

            active_ids = {item.item_id for item in current}
            stale_ids = set(existing) - active_ids
            connection.executemany(
                "DELETE FROM library_items WHERE item_id = ?",
                ((item_id,) for item_id in stale_ids),
            )

            added = updated = 0
            for item in current:
                content_hash = _content_hash(item)
                old = existing.get(item.item_id)
                if old is None:
                    added += 1
                else:
                    metadata_changed = any((
                        old["kind"] != item.kind,
                        old["name"] != item.name,
                        old["path"] != item.path,
                        old["plugin"] != item.plugin,
                        old["category"] != item.category,
                        old["description"] != item.description,
                        old["content_hash"] != content_hash,
                        old["modified_ns"] != item.modified_ns,
                        old["size_bytes"] != item.size_bytes,
                    ))
                    embedding_changed = (
                        encoder is not None
                        and (
                            old["embedding_model"] != EMBEDDING_MODEL
                            or old["embedding"] is None
                        )
                    )
                    if metadata_changed or embedding_changed:
                        updated += 1

                vector = vectors.get(item.item_id)
                if vector is not None:
                    embedding_model = EMBEDDING_MODEL
                    embedding_blob = _pack_vector(vector)
                elif old and old["content_hash"] == content_hash:
                    embedding_model = old["embedding_model"]
                    embedding_blob = old["embedding"]
                else:
                    embedding_model = None
                    embedding_blob = None

                connection.execute(
                    """
                    INSERT INTO library_items (
                        item_id, kind, name, path, plugin, category, description,
                        search_text, content_hash, modified_ns, size_bytes,
                        embedding_model, embedding
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(item_id) DO UPDATE SET
                        kind=excluded.kind, name=excluded.name, path=excluded.path,
                        plugin=excluded.plugin, category=excluded.category,
                        description=excluded.description, search_text=excluded.search_text,
                        content_hash=excluded.content_hash, modified_ns=excluded.modified_ns,
                        size_bytes=excluded.size_bytes,
                        embedding_model=excluded.embedding_model, embedding=excluded.embedding
                    """,
                    (
                        item.item_id, item.kind, item.name, item.path, item.plugin,
                        item.category, item.description, item.search_text, content_hash,
                        item.modified_ns, item.size_bytes, embedding_model, embedding_blob,
                    ),
                )

            total = len(current)
            semantic_count = connection.execute(
                "SELECT COUNT(*) FROM library_items WHERE embedding_model = ?",
                (EMBEDDING_MODEL,),
            ).fetchone()[0]

        return {
            "indexed": total,
            "added": added,
            "updated": updated,
            "removed": len(stale_ids),
            "semantic_embeddings": semantic_count,
            "semantic_model": EMBEDDING_MODEL if semantic_count else None,
        }

    def status(self) -> dict:
        if not self.path.is_file():
            return {
                "indexed": False,
                "path": str(self.path),
                "total": 0,
                "by_kind": {},
                "semantic_embeddings": 0,
                "semantic_model": None,
            }
        with self._open() as connection:
            rows = connection.execute(
                "SELECT kind, COUNT(*) AS count FROM library_items GROUP BY kind"
            ).fetchall()
            semantic_count = connection.execute(
                "SELECT COUNT(*) FROM library_items WHERE embedding_model = ?",
                (EMBEDDING_MODEL,),
            ).fetchone()[0]
        by_kind = {row["kind"]: row["count"] for row in rows}
        total = sum(by_kind.values())
        return {
            "indexed": True,
            "path": str(self.path),
            "total": total,
            "by_kind": by_kind,
            "semantic_embeddings": semantic_count,
            "semantic_model": EMBEDDING_MODEL if semantic_count else None,
        }

    def records(self) -> list[sqlite3.Row]:
        if not self.path.is_file():
            return []
        with self._open() as connection:
            return connection.execute(
                "SELECT item_id, kind, name, path, plugin, category, description, "
                "search_text, embedding_model, embedding FROM library_items"
            ).fetchall()
