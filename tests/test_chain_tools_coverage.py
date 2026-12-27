import pytest
from fastmcp import Client

from fl_studio_mcp.server import build_server
from fl_studio_mcp.tools import chains as tools


@pytest.mark.asyncio
async def test_chain_listing_and_installed_plugin_filters(monkeypatch):
    monkeypatch.setattr(tools.ch, "describe", lambda: {"vocal": [{"role": "eq"}]})
    monkeypatch.setattr(tools.pl, "list_installed", lambda: {
        "found": True, "path": "plugins", "counts": {"effects": 2, "generators": 1},
        "effects": [{"name": "EQ"}], "generators": [{"name": "Synth"}],
    })
    monkeypatch.setattr(tools.pl, "effects_by_role", lambda effects: {"eq": effects})
    async with Client(build_server()) as client:
        listed = (await client.call_tool("fl_list_chains")).data
        all_plugins = (await client.call_tool("fl_list_installed_plugins")).data
        effects = (await client.call_tool(
            "fl_list_installed_plugins", {"kind": "EFFECTS"}
        )).data
        generators = (await client.call_tool(
            "fl_list_installed_plugins", {"kind": "generators"}
        )).data
    assert listed["chains"]["vocal"][0]["role"] == "eq"
    assert all_plugins["effects_by_role"]["eq"] == [{"name": "EQ"}]
    assert all_plugins["generators"] == [{"name": "Synth"}]
    assert effects["effects"] == [{"name": "EQ"}]
    assert "generators" not in effects
    assert generators["generators"] == [{"name": "Synth"}]
    assert "effects" not in generators


@pytest.mark.asyncio
async def test_installed_plugins_reports_missing_database(monkeypatch):
    monkeypatch.setattr(tools.pl, "list_installed", lambda: {
        "found": False, "error": "plugin database absent"
    })
    async with Client(build_server()) as client:
        result = (await client.call_tool("fl_list_installed_plugins")).data
    assert result == {"ok": False, "found": False, "error": "plugin database absent"}


@pytest.mark.asyncio
async def test_setup_chain_returns_ordered_loaded_steps_and_library(monkeypatch):
    class Bridge:
        def call(self, *_a, **_k):
            return {"slots": [{"slot": 0, "name": "Parametric EQ"}]}

    monkeypatch.setattr(tools, "get_bridge", lambda: Bridge())
    monkeypatch.setattr(tools.ch, "plan_chain", lambda _kind, _plugins: {
        "ok": True, "chain_type": "vocal", "missing": ["compressor"],
        "steps": [
            {"role": "eq", "plugin": "Parametric EQ", "slot": 0,
             "tool": "fl_apply_eq_intent", "intent": "remove_mud"}
        ],
    })
    monkeypatch.setattr(tools.pl, "list_installed", lambda: {
        "found": True, "effects": [{"name": "Compressor"}]
    })
    monkeypatch.setattr(tools.pl, "effects_by_role", lambda _effects: {"compressor": ["Comp"]})
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_setup_chain", {"track": 2, "chain_type": "vocal"}
        )).data
    assert result["ok"] is True
    assert result["loaded_plugins"] == ["Parametric EQ"]
    assert result["configure_now"][0]["apply"] == {
        "tool": "fl_apply_eq_intent",
        "args": {"track": 2, "slot": 0, "intent": "remove_mud"},
    }
    assert result["missing_roles"] == ["compressor"]
    assert result["installed_effects_by_role"] == {"compressor": ["Comp"]}
    assert result["library_found"] is True


@pytest.mark.asyncio
async def test_setup_chain_handles_unknown_recipe_bridge_error_and_no_library(monkeypatch):
    monkeypatch.setattr(tools, "get_bridge", lambda: type(
        "Bridge", (), {"call": lambda *_a, **_k: {"slots": []}}
    )())
    monkeypatch.setattr(tools.ch, "plan_chain", lambda *_a: {
        "ok": False, "error": "unknown recipe", "available": ["vocal"]
    })
    async with Client(build_server()) as client:
        invalid = (await client.call_tool(
            "fl_setup_chain", {"track": 1, "chain_type": "wrong"}
        )).data
    assert invalid["error"] == "unknown recipe"

    monkeypatch.setattr(tools, "get_bridge", lambda: type(
        "Bridge", (), {"call": lambda *_a, **_k: (_ for _ in ()).throw(OSError("offline"))}
    )())
    async with Client(build_server()) as client:
        failed = (await client.call_tool(
            "fl_setup_chain", {"track": 1, "chain_type": "vocal"}
        )).data
    assert failed == {"ok": False, "error": "OSError: offline"}

    monkeypatch.setattr(tools, "get_bridge", lambda: type(
        "Bridge", (), {"call": lambda *_a, **_k: {"slots": []}}
    )())
    monkeypatch.setattr(tools.ch, "plan_chain", lambda *_a: {
        "ok": True, "chain_type": "vocal", "missing": [], "steps": []
    })
    monkeypatch.setattr(tools.pl, "list_installed", lambda: {"found": False})
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_setup_chain", {"track": 1, "chain_type": "vocal"}
        )).data
    assert result["library_found"] is False
    assert result["installed_effects_by_role"] == {}
