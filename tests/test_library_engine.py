import builtins
import sys
import types
from dataclasses import replace
from pathlib import Path

import pytest

from fl_studio_mcp.engines.library import indexer, scanner, search
from fl_studio_mcp.engines.library.models import LibraryItem


def _file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def _item(item_id, name, description, *, kind="preset", plugin="Vital"):
    return LibraryItem(
        item_id=item_id,
        kind=kind,
        name=name,
        path=f"C:/library/{name}",
        plugin=plugin,
        category="instrument",
        description=description,
    )


class _Embedder:
    def __init__(self):
        self.calls = []

    def embed(self, texts):
        self.calls.append(list(texts))
        return [(1.0, 0.0) if "warm" in text.lower() else (0.0, 1.0) for text in texts]


def test_scan_catalogs_plugins_presets_and_sample_metadata(monkeypatch, tmp_path):
    plugin_db = tmp_path / "Installed"
    _file(plugin_db / "Effects" / "VST" / "Fruity Reverb.fst")
    _file(plugin_db / "Effects" / "VST3" / "Fruity Reverb.FST")
    _file(plugin_db / "Generators" / "VST" / "Vital.fst")
    presets = tmp_path / "FL Studio" / "Presets"
    _file(presets / "Plugin presets" / "Vital" / "Warm Pad.fst")
    _file(presets / "Channel presets" / "Kick.fst")
    _file(presets / "Mixer presets" / "Vocal Bus.fst")
    serum = tmp_path / "Serum"
    _file(serum / "Bass" / "BA Warm.serumpreset")
    samples = tmp_path / "Samples"
    _file(samples / "Drums" / "Kick One.wav")
    _file(samples / "Drums" / "skip.txt")

    monkeypatch.setattr(scanner.plugin_library, "find_plugin_db", lambda: str(plugin_db))
    monkeypatch.setattr(scanner.preset_library, "find_fl_presets", lambda: str(presets))
    monkeypatch.setattr(scanner.preset_library, "find_serum_presets", lambda: str(serum))
    monkeypatch.setenv("FLSTUDIO_MCP_SAMPLE_DIRS", str(samples))

    items, roots = scanner.scan_library()
    assert len(items) == 7
    assert roots["sample_directories"] == [str(samples)]
    assert roots["missing_sample_directories"] == []
    plugins = [item for item in items if item.kind == "plugin"]
    assert {(item.name, item.category) for item in plugins} == {
        ("Fruity Reverb", "effect"), ("Vital", "instrument"),
    }
    presets_found = {item.name: item for item in items if item.kind == "preset"}
    assert presets_found["Warm Pad"].plugin == "Vital"
    assert presets_found["BA Warm"].plugin == "Serum"
    assert presets_found["BA Warm"].category == "Bass"
    sample = next(item for item in items if item.kind == "sample")
    assert sample.name == "Kick One" and sample.category == "Drums"
    assert sample.size_bytes == 0 and sample.modified_ns is not None
    assert "Drums" in sample.search_text


def test_scan_default_sample_roots_and_missing_configured_roots(monkeypatch, tmp_path):
    data = tmp_path / "Image-Line"
    packs = data / "FL Studio 2026" / "Data" / "Patches" / "Packs"
    audio = data / "FL Studio 2026" / "Audio"
    _file(packs / "Drums" / "Kick.wav")
    _file(audio / "Recorded" / "Take.flac")
    monkeypatch.delenv("FLSTUDIO_MCP_SAMPLE_DIRS", raising=False)
    monkeypatch.setattr(scanner, "image_line_dirs", lambda: [data])
    monkeypatch.setattr(scanner.plugin_library, "find_plugin_db", lambda: None)
    monkeypatch.setattr(scanner.preset_library, "find_fl_presets", lambda: None)
    monkeypatch.setattr(scanner.preset_library, "find_serum_presets", lambda: None)
    items, roots = scanner.scan_library()
    assert {item.name for item in items} == {"Kick", "Take"}
    assert len(roots["sample_directories"]) == 2

    missing = tmp_path / "not-mounted"
    monkeypatch.setenv("FLSTUDIO_MCP_SAMPLE_DIRS", str(missing))
    items, roots = scanner.scan_library()
    assert items == []
    assert roots["missing_sample_directories"] == [str(missing)]


def test_sqlite_index_upserts_removes_and_reports_empty_indexes(tmp_path):
    index = indexer.LibraryIndex(tmp_path / "library.sqlite3")
    first = _item("a", "Warm Pad", "warm evolving pad")
    second = _item("b", "Bright Lead", "bright lead")
    assert index.index([first, second]) == {
        "indexed": 2,
        "added": 2,
        "updated": 0,
        "removed": 0,
        "semantic_embeddings": 0,
        "semantic_model": None,
    }
    assert index.status()["by_kind"] == {"preset": 2}

    changed = _item("a", "Warm Pad", "warm atmospheric pad")
    result = index.index([changed])
    assert result["indexed"] == 1 and result["updated"] == 1 and result["removed"] == 1
    assert index.records()[0]["description"] == "warm atmospheric pad"

    empty = index.index([])
    assert empty["indexed"] == 0 and empty["removed"] == 1
    assert index.status()["indexed"] is True and index.status()["total"] == 0


def test_sqlite_index_counts_filesystem_metadata_changes(tmp_path):
    index = indexer.LibraryIndex(tmp_path / "library.sqlite3")
    original = replace(
        _item("sample", "Kick", "drum sample", kind="sample"), size_bytes=12
    )
    index.index([original])
    changed = replace(original, modified_ns=42, size_bytes=13)
    result = index.index([changed])
    assert result["updated"] == 1


def test_embeddings_are_incremental_and_search_is_hybrid(tmp_path):
    index = indexer.LibraryIndex(tmp_path / "library.sqlite3")
    embedder = _Embedder()
    warm = _item("warm", "Warm Pad", "warm evolving ambient pad")
    bright = _item("bright", "Bright Bass", "bright bass pluck")

    result = index.index([warm, bright], encoder=embedder)
    assert result["semantic_embeddings"] == 2
    assert len(embedder.calls) == 1 and len(embedder.calls[0]) == 2
    index.index([warm, bright], encoder=embedder)
    assert len(embedder.calls) == 1

    matches = search.search_library(
        index, "lush atmosphere", query_embedding=(0.9, 0.1)
    )
    assert matches[0]["name"] == "Warm Pad"
    assert matches[0]["semantic_score"] > matches[1]["semantic_score"]
    lexical = search.search_library(index, "bass", kinds=["preset"], plugin_filter="Vital")
    assert [match["name"] for match in lexical] == ["Bright Bass"]

    revised = _item("warm", "Warm Pad", "cool evolving ambient pad")
    updated = index.index([revised, bright], encoder=embedder)
    assert updated["updated"] == 1 and updated["semantic_embeddings"] == 2
    assert len(embedder.calls) == 2


def test_search_validation_and_embedding_shape_guards(tmp_path):
    index = indexer.LibraryIndex(tmp_path / "library.sqlite3")
    item = _item("a", "Warm Pad", "warm pad")
    index.index([item], encoder=_Embedder())
    with pytest.raises(ValueError, match="at least one searchable word"):
        search.search_library(index, " !!! ")
    with pytest.raises(ValueError, match="dimensions do not match"):
        search.search_library(index, "warm", query_embedding=(1.0,))
    with pytest.raises(ValueError, match="invalid byte length"):
        indexer.unpack_vector(b"\x00")


def test_embedding_model_dependency_and_cache_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(indexer, "_EMBEDDER", None)
    real_import = builtins.__import__

    def no_fastembed(name, *args, **kwargs):
        if name == "fastembed":
            raise ImportError("not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_fastembed)
    with pytest.raises(indexer.LibraryDependencyMissing, match="library-semantic"):
        indexer.load_embedding_model()

    monkeypatch.setattr(builtins, "__import__", real_import)
    fake = types.ModuleType("fastembed")

    class MissingModel:
        def __init__(self, **_kwargs):
            raise ValueError("not cached")

    fake.TextEmbedding = MissingModel
    monkeypatch.setitem(sys.modules, "fastembed", fake)
    monkeypatch.setattr(indexer, "_cache_root", lambda: tmp_path)
    with pytest.raises(indexer.LibraryModelUnavailable, match="allow_model_download=True"):
        indexer.load_embedding_model()
    monkeypatch.setattr(indexer, "_EMBEDDER", None)


def test_default_index_path_can_be_overridden(monkeypatch, tmp_path):
    explicit = tmp_path / "catalog.db"
    monkeypatch.setenv("FLSTUDIO_MCP_LIBRARY_DB", str(explicit))
    assert indexer.default_index_path() == explicit
    monkeypatch.delenv("FLSTUDIO_MCP_LIBRARY_DB")
    monkeypatch.setenv("FLSTUDIO_MCP_CACHE_DIR", str(tmp_path / "cache"))
    assert indexer.default_index_path() == tmp_path / "cache" / "library.sqlite3"
