import pytest
from fastmcp import Client, FastMCP

from fl_studio_mcp.tools import presets


async def _call(name, args=None):
    server = FastMCP("presets-test")
    presets.register(server)
    async with Client(server) as client:
        result = await client.call_tool(name, args or {})
    return result.data


@pytest.mark.asyncio
async def test_list_presets_missing_filter_and_capped_results(monkeypatch):
    monkeypatch.setattr(
        presets.pre, "list_presets", lambda **_kw: {"found": False, "error": "missing"}
    )
    assert (await _call("fl_list_presets")) == {
        "ok": False, "found": False, "error": "missing",
    }

    library = {
        "found": True, "count": 201,
        "presets": {"Factory": [f"Preset {n}" for n in range(201)]},
    }
    monkeypatch.setattr(presets.pre, "list_presets", lambda **_kw: library)
    summary = await _call("fl_list_presets")
    assert summary["ok"] is True and summary["count"] == 201
    filtered = await _call("fl_list_presets", {"plugin_filter": "Serum"})
    assert filtered["ok"] is True and len(filtered["presets"]["Factory"]) == 200
    assert "capped to 200" in filtered["note"]

    monkeypatch.setattr(
        presets.pre, "list_presets",
        lambda **_kw: {"found": True, "count": 0, "presets": {}},
    )
    empty = await _call("fl_list_presets", {"plugin_filter": "Unknown"})
    assert "no presets for that plugin" in empty["note"]


@pytest.mark.asyncio
async def test_suggest_presets_empty_and_ranked_fallback(monkeypatch):
    monkeypatch.setattr(presets.pre, "list_presets", lambda **_kw: {"found": False})
    assert (await _call(
        "fl_suggest_preset", {"plugin": "Serum", "description": "bright bass"}
    )) == {"ok": False, "found": False}

    monkeypatch.setattr(
        presets.pre, "list_presets",
        lambda **_kw: {"found": True, "presets": {"Factory": []}},
    )
    empty = await _call(
        "fl_suggest_preset", {"plugin": "Serum", "description": "bright bass"}
    )
    assert empty["available"] == 0 and empty["matches"] == []

    monkeypatch.setattr(
        presets.pre, "list_presets",
        lambda **_kw: {"found": True, "presets": {"Factory": ["Warm Bass", "Bright Lead"]}},
    )
    monkeypatch.setattr(presets.pre, "score_presets", lambda *_a: [])
    fallback = await _call(
        "fl_suggest_preset", {"plugin": "Serum", "description": "bright bass"}
    )
    assert fallback["matches"] == ["Warm Bass", "Bright Lead"]
    assert fallback["available"] == 2
