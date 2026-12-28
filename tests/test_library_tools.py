import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from fl_studio_mcp.engines.library import indexer
from fl_studio_mcp.engines.library.models import LibraryItem
from fl_studio_mcp.tools import library


class _Embedder:
    def embed(self, texts):
        return [(1.0, 0.0) for _ in texts]


def _item():
    return LibraryItem(
        item_id="preset:warm",
        kind="preset",
        name="Warm Pad",
        path="C:/presets/Warm Pad.fst",
        plugin="Vital",
        category="plugin preset",
        description="warm evolving ambient pad",
    )


async def _call(name, args=None):
    server = FastMCP("library-test")
    library.register(server)
    async with Client(server) as client:
        result = await client.call_tool(name, args or {})
    return result.data


@pytest.mark.asyncio
async def test_model_download_requires_semantic_indexing():
    server = FastMCP("library-test")
    library.register(server)
    async with Client(server) as client:
        with pytest.raises(ToolError, match="requires build_semantic=True"):
            await client.call_tool(
                "fl_library_index", {"allow_model_download": True}
            )


@pytest.mark.asyncio
async def test_library_tools_index_status_and_lexical_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("FLSTUDIO_MCP_LIBRARY_DB", str(tmp_path / "library.sqlite3"))
    monkeypatch.setattr(
        library, "scan_library",
        lambda: ([_item()], {"sample_directories": [], "missing_sample_directories": []}),
    )
    missing = await _call("fl_library_search", {"query": "warm pad"})
    assert missing["ok"] is False and missing["status"] == "NOT_INDEXED"

    indexed = await _call("fl_library_index")
    assert indexed["ok"] is True and indexed["indexed"] == 1
    assert indexed["semantic_status"] == "not_requested"
    status = await _call("fl_library_status")
    assert status["by_kind"] == {"preset": 1}

    matches = await _call("fl_library_search", {
        "query": "warm pad", "kinds": ["preset"], "plugin_filter": "Vital",
    })
    assert matches["search_mode"] == "lexical"
    assert matches["semantic"]["available"] is False
    assert matches["matches"][0]["name"] == "Warm Pad"


@pytest.mark.asyncio
async def test_index_reports_missing_optional_model_but_keeps_lexical_catalog(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("FLSTUDIO_MCP_LIBRARY_DB", str(tmp_path / "library.sqlite3"))
    monkeypatch.setattr(library, "scan_library", lambda: ([_item()], {}))

    def missing_model(**_kwargs):
        raise indexer.LibraryDependencyMissing("optional extra missing")

    monkeypatch.setattr(library, "load_embedding_model", missing_model)
    result = await _call("fl_library_index", {"build_semantic": True})
    assert result["ok"] is False and result["status"] == "SEMANTIC_UNAVAILABLE"
    assert result["lexical_index"]["indexed"] == 1
    assert indexer.LibraryIndex().status()["by_kind"] == {"preset": 1}


@pytest.mark.asyncio
async def test_local_embeddings_are_used_for_index_and_search(monkeypatch, tmp_path):
    monkeypatch.setenv("FLSTUDIO_MCP_LIBRARY_DB", str(tmp_path / "library.sqlite3"))
    monkeypatch.setattr(library, "scan_library", lambda: ([_item()], {}))
    monkeypatch.setattr(library, "load_embedding_model", lambda **_kwargs: _Embedder())

    indexed = await _call("fl_library_index", {"build_semantic": True})
    assert indexed["ok"] is True and indexed["semantic_status"] == "ready"
    assert indexed["semantic_embeddings"] == 1
    result = await _call("fl_library_search", {"query": "atmospheric sound"})
    assert result["search_mode"] == "hybrid"
    assert result["semantic"]["available"] is True
    assert result["matches"][0]["semantic_score"] == 1.0


@pytest.mark.asyncio
async def test_empty_catalog_does_not_initialize_or_download_model(monkeypatch, tmp_path):
    monkeypatch.setenv("FLSTUDIO_MCP_LIBRARY_DB", str(tmp_path / "library.sqlite3"))
    monkeypatch.setattr(library, "scan_library", lambda: ([], {"sample_directories": []}))

    def should_not_load(**_kwargs):
        raise AssertionError("an empty catalog must not initialize a model")

    monkeypatch.setattr(library, "load_embedding_model", should_not_load)
    result = await _call(
        "fl_library_index",
        {"build_semantic": True, "allow_model_download": True},
    )
    assert result["ok"] is True and result["semantic_status"] == "empty"
    assert result["indexed"] == 0


@pytest.mark.asyncio
async def test_search_falls_back_when_local_model_is_not_available(monkeypatch, tmp_path):
    monkeypatch.setenv("FLSTUDIO_MCP_LIBRARY_DB", str(tmp_path / "library.sqlite3"))
    monkeypatch.setattr(library, "scan_library", lambda: ([_item()], {}))
    monkeypatch.setattr(library, "load_embedding_model", lambda **_kwargs: _Embedder())
    indexed = await _call("fl_library_index", {"build_semantic": True})
    assert indexed["semantic_status"] == "ready"

    def model_missing(**_kwargs):
        raise indexer.LibraryModelUnavailable("not cached")

    monkeypatch.setattr(library, "load_embedding_model", model_missing)
    result = await _call("fl_library_search", {"query": "warm pad"})
    assert result["search_mode"] == "lexical"
    assert result["semantic"]["available"] is False
    assert result["matches"][0]["name"] == "Warm Pad"
