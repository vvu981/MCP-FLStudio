"""MCP tools for indexing and searching local music libraries."""

from __future__ import annotations

from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import Field

from ..engines.library.indexer import (
    EMBEDDING_MODEL,
    LibraryDependencyMissing,
    LibraryIndex,
    LibraryModelUnavailable,
    load_embedding_model,
)
from ..engines.library.scanner import scan_library
from ..engines.library.search import search_library


def register(mcp: FastMCP) -> None:
    _RO = {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": True}

    @mcp.tool(annotations={
        "title": "Index local music libraries",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    })
    def fl_library_index(
        build_semantic: Annotated[bool, Field(
            description="Create local text embeddings as well as the lexical index. "
                        "Requires the optional library-semantic extra."
        )] = False,
        allow_model_download: Annotated[bool, Field(
            description="Explicitly allow downloading the embedding model on first use. "
                        "Ignored unless build_semantic=True."
        )] = False,
    ) -> dict:
        """Scan installed plugins, FL/Serum presets, and configured sample folders.

        The scan reads filenames and file metadata only; it does not open preset
        or audio contents. Semantic indexing is opt-in and uses a local model.
        Model downloads require allow_model_download=True.
        """
        if allow_model_download and not build_semantic:
            raise ValueError("allow_model_download requires build_semantic=True.")

        items, roots = scan_library()
        index = LibraryIndex()
        if not items:
            result = index.index([])
            return {
                "ok": True,
                **result,
                "by_kind": {},
                "roots": roots,
                "semantic_status": "empty",
            }
        if not build_semantic:
            result = index.index(items)
            return {
                "ok": True,
                **result,
                "by_kind": _count_kinds(items),
                "roots": roots,
                "semantic_status": "not_requested",
                "next_step": (
                    "Call fl_library_search for lexical results, or install "
                    "the library-semantic extra and re-index with build_semantic=True."
                ),
            }

        try:
            encoder = load_embedding_model(allow_download=allow_model_download)
        except (LibraryDependencyMissing, LibraryModelUnavailable) as exc:
            result = index.index(items)
            return {
                "ok": False,
                "status": "SEMANTIC_UNAVAILABLE",
                "error": str(exc),
                "lexical_index": result,
                "by_kind": _count_kinds(items),
                "roots": roots,
            }

        result = index.index(items, encoder=encoder)
        return {
            "ok": True,
            **result,
            "by_kind": _count_kinds(items),
            "roots": roots,
            "semantic_status": "ready" if result["semantic_embeddings"] else "empty",
        }

    @mcp.tool(annotations={"title": "Search local music libraries", **_RO})
    def fl_library_search(
        query: Annotated[str, Field(min_length=1, description=(
            "Natural-language description or names to search, e.g. 'warm evolving pad' "
            "or 'kick one shot'."
        ))],
        kinds: Annotated[list[Literal["plugin", "preset", "sample"]] | None, Field(
            description="Optional item types to include. Omit to search all types."
        )] = None,
        plugin_filter: Annotated[str | None, Field(
            description="Optional plugin name filter for presets, e.g. 'Serum'."
        )] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 15,
        semantic: Annotated[bool, Field(
            description="Use cached local embeddings when available; never downloads a model."
        )] = True,
    ) -> dict:
        """Search indexed plugins, presets, and audio samples.

        Embeddings describe filenames and folder metadata, not the sound inside
        audio or preset files. If embeddings are unavailable, the response
        explicitly reports lexical-only ranking.
        """
        index = LibraryIndex()
        status = index.status()
        if not status["indexed"]:
            return {
                "ok": False,
                "status": "NOT_INDEXED",
                "error": "The local music library has not been indexed.",
                "next_step": "Call fl_library_index() first.",
            }

        query_embedding = None
        semantic_status: dict = {"requested": semantic, "available": False}
        if semantic and status["semantic_embeddings"]:
            try:
                encoder = load_embedding_model(allow_download=False)
            except (LibraryDependencyMissing, LibraryModelUnavailable) as exc:
                semantic_status["reason"] = str(exc)
            else:
                vectors = list(encoder.embed([query]))
                if len(vectors) != 1:
                    raise RuntimeError(
                        "Embedding model returned a different number of vectors than inputs."
                    )
                query_embedding = tuple(float(value) for value in vectors[0])
                semantic_status.update({"available": True, "model": EMBEDDING_MODEL})
        elif semantic:
            semantic_status["reason"] = (
                "No semantic vectors are stored. Re-index with build_semantic=True."
            )
        else:
            semantic_status["reason"] = "Semantic ranking was disabled for this search."

        matches = search_library(
            index,
            query,
            kinds=kinds,
            plugin_filter=plugin_filter,
            limit=limit,
            query_embedding=query_embedding,
        )
        return {
            "ok": True,
            "query": query,
            "search_mode": "hybrid" if query_embedding is not None else "lexical",
            "semantic": semantic_status,
            "count": len(matches),
            "matches": matches,
            "score_note": "Scores are ranking signals, not calibrated probabilities.",
        }

    @mcp.tool(annotations={"title": "Get local music library index status", **_RO})
    def fl_library_status() -> dict:
        """Return counts for the local catalog without scanning asset folders."""
        return {"ok": True, **LibraryIndex().status()}


def _count_kinds(items) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    return counts
