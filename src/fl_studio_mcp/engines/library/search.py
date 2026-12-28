"""Hybrid text and embedding search over the local music library index."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence

from .indexer import EMBEDDING_MODEL, LibraryIndex, unpack_vector

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


def _tokens(text: str) -> set[str]:
    return {token.casefold() for token in _TOKEN.findall(text)}


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        raise ValueError("Query and library embedding dimensions do not match.")
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return max(0.0, sum(a * b for a, b in zip(left, right, strict=True)) /
               (left_norm * right_norm))


def search_library(
    index: LibraryIndex,
    query: str,
    *,
    kinds: Sequence[str] | None = None,
    plugin_filter: str | None = None,
    limit: int = 15,
    query_embedding: Sequence[float] | None = None,
) -> list[dict]:
    """Rank indexed items by lexical overlap and, when available, cosine similarity."""
    query_tokens = _tokens(query)
    if not query_tokens:
        raise ValueError("Search query must contain at least one searchable word.")
    selected_kinds = set(kinds or ())
    wanted_plugin = plugin_filter.casefold() if plugin_filter else None
    ranked: list[tuple[float, dict]] = []

    for row in index.records():
        if selected_kinds and row["kind"] not in selected_kinds:
            continue
        if wanted_plugin and wanted_plugin not in (row["plugin"] or "").casefold():
            continue

        item_tokens = _tokens(row["search_text"])
        lexical_score = len(query_tokens & item_tokens) / len(query_tokens)
        semantic_score = None
        if (
            query_embedding is not None
            and row["embedding"] is not None
            and row["embedding_model"] == EMBEDDING_MODEL
        ):
            semantic_score = _cosine(query_embedding, unpack_vector(row["embedding"]))

        if semantic_score is None:
            score = lexical_score
        else:
            score = 0.7 * semantic_score + 0.3 * lexical_score
        if score <= 0:
            continue

        ranked.append((score, {
            "id": row["item_id"],
            "kind": row["kind"],
            "name": row["name"],
            "path": row["path"],
            "plugin": row["plugin"],
            "category": row["category"],
            "description": row["description"],
            "score": round(score, 6),
            "lexical_score": round(lexical_score, 6),
            "semantic_score": (
                round(semantic_score, 6) if semantic_score is not None else None
            ),
        }))

    ranked.sort(key=lambda result: (-result[0], result[1]["name"].casefold()))
    return [result for _, result in ranked[:max(1, limit)]]
