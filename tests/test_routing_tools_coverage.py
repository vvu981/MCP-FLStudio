from types import SimpleNamespace

import pytest
from fastmcp import Client

from fl_studio_mcp import protocol
from fl_studio_mcp.server import build_server
from fl_studio_mcp.tools import routing


def test_routing_pure_entries_and_default_name_rules():
    route = routing._route_write_entry(2, 0, False)
    assert route["snap_scope"] == "route:2:0"
    assert route["params"] == {"src": 2, "dst": 0, "enabled": False}
    assert route["restore"]({"src": 2, "dst": 0, "enabled": True}) == {
        "command": protocol.CMD_MIXER_SET_ROUTE,
        "params": {"src": 2, "dst": 0, "enabled": True},
    }

    rename = routing._bus_rename_entry(4, "Drums")
    assert rename["params"] == {"track": 4, "name": "Drums"}
    assert rename["restore"]({"name": "Old"}) == {
        "command": protocol.CMD_MIXER_SET_NAME,
        "params": {"track": 4, "name": "Old"},
    }
    assert routing._looks_default_channel_name(None)
    assert routing._looks_default_channel_name("Channel 1")
    assert routing._looks_default_channel_name("Sampler (missing)")
    assert not routing._looks_default_channel_name("Kick")
    assert routing._is_default_mixer_name(0, "Master")
    assert routing._is_default_mixer_name(2, "Insert 2")
    assert not routing._is_default_mixer_name(2, "Bass Bus")


def test_detect_cleanup_skips_linked_buses_named_and_plugin_tracks(monkeypatch):
    channels = [
        {"channel": 0, "name": "Sampler", "target_mixer_track": 1},
        {"channel": 1, "name": "Channel 2", "target_mixer_track": None},
        {"channel": 2, "name": "Kick", "target_mixer_track": 4},
    ]
    tracks = [
        {"i": 0, "name": "Master"},
        {"i": 1, "name": "Insert 1"},
        {"i": 2, "name": "Insert 2"},
        {"i": 3, "name": "Drum Bus", "routes_to": [{"dst": 2}]},
        {"i": 4, "name": "Insert 4"},
        {"i": 5, "name": "Insert 5"},
    ]
    monkeypatch.setattr(
        routing, "fetch_all_pages",
        lambda _b, command, _key: (
            {"channels": channels}
            if command == protocol.CMD_CHANNEL_ROUTING_SUMMARY
            else {"routing": tracks + [{"i": 6, "name": "Insert 6"}]}
        ),
    )
    calls = []

    class Bridge:
        def call(self, cmd, params):
            calls.append(params["track"])
            return {"slots": [{"slot": 0}]} if params["track"] == 5 else {"slots": []}

    result = routing.detect_cleanup(Bridge(), max_plugin_checks=1)
    assert result["empty_channel_candidates"] == [
        {"channel": 0, "name": "Sampler"},
        {"channel": 1, "name": "Channel 2"},
    ]
    assert result["unused_mixer_tracks"] == []
    assert result["unused_mixer_track_truncated"] is True
    assert calls == [5]


def test_detect_cleanup_includes_unplugged_candidates_and_ignores_routed_bus(monkeypatch):
    monkeypatch.setattr(
        routing, "fetch_all_pages",
        lambda _b, command, _key: (
            {"channels": []}
            if command == protocol.CMD_CHANNEL_ROUTING_SUMMARY
            else {"routing": [
                {"i": 0, "name": "Master"},
                {"i": 2, "name": "Insert 2", "routes_to": [{"dst": 7}]},
                {"i": 7, "name": "Insert 7"},
                {"i": 8, "name": "Insert 8"},
                {"i": 9, "name": "Drum Bus", "routes_to": [{"dst": 2}]},
            ]}
        ),
    )
    result = routing.detect_cleanup(
        SimpleNamespace(call=lambda *_a, **_k: {"slots": []})
    )
    assert result["unused_mixer_tracks"] == [{"track": 8, "name": "Insert 8"}]
    assert result["unused_mixer_track_truncated"] is False
    assert result["channel_emptiness_reliable"] is False


@pytest.mark.asyncio
async def test_read_only_routing_tools_delegate(monkeypatch):
    calls = []
    class Bridge:
        def call(self, cmd, params):
            return {"command": cmd, **params}

    bridge = Bridge()
    monkeypatch.setattr(routing, "get_bridge", lambda: bridge)
    monkeypatch.setattr(
        routing, "fetch_all_pages",
        lambda bridge, command, key: calls.append((bridge, command, key)) or {"total": 0, key: []},
    )
    detected = []
    monkeypatch.setattr(
        routing, "detect_cleanup",
        lambda value: detected.append(value) or {"unused_mixer_tracks": []},
    )
    async with Client(build_server()) as client:
        single = (await client.call_tool("fl_get_routing", {"track": 2})).data
        all_routes = (await client.call_tool("fl_get_routing_all")).data
        channel_routes = (await client.call_tool("fl_get_channel_routing")).data
        cleanup = (await client.call_tool("fl_detect_cleanup_candidates")).data
    assert single["track"] == 2
    assert all_routes["total"] == 0
    assert channel_routes["total"] == 0
    assert cleanup["unused_mixer_tracks"] == []
    assert detected == [bridge]
    assert calls == [
        (bridge, protocol.CMD_MIXER_GET_ROUTING_ALL, "routing"),
        (bridge, protocol.CMD_CHANNEL_ROUTING_SUMMARY, "channels"),
    ]


@pytest.mark.asyncio
async def test_set_route_and_group_tracks_validate_and_build_safe_writes(monkeypatch):
    monkeypatch.setattr(routing, "get_bridge", lambda: "bridge")
    safe_write_calls = []
    monkeypatch.setattr(
        routing, "safety",
        SimpleNamespace(safe_write=lambda *args, **kwargs: (
            safe_write_calls.append((args, kwargs)) or {"ok": True, "verified": True}
        )),
    )
    async with Client(build_server()) as client:
        route = (await client.call_tool(
            "fl_set_route", {"src": 2, "dst": 3, "enabled": False}
        )).data
    assert route["verified"] is True
    assert safe_write_calls[0][1]["params"] == {"src": 2, "dst": 3, "enabled": False}

    grouped = []

    def safe_group(_bridge, **kwargs):
        grouped.extend(kwargs["writes"])
        return {"after": [{"ok": True}]}

    monkeypatch.setattr(
        routing, "safety", SimpleNamespace(safe_write_group=safe_group)
    )
    async with Client(build_server()) as client:
        invalid = (await client.call_tool(
            "fl_group_tracks", {"sources": [0, 3], "bus": 3}
        )).data
        success = (await client.call_tool(
            "fl_group_tracks", {"sources": [0, 2, 2, 3], "bus": 3, "name": "Drums"}
        )).data
    assert invalid["ok"] is False
    assert success["sources"] == [2, 2]
    assert success["bus"] == 3
    assert len(grouped) == 6
    assert grouped[-1]["params"] == {"track": 3, "name": "Drums"}
    assert grouped[-1]["restore"]({"name": "Old"})["params"]["name"] == "Old"


@pytest.mark.asyncio
async def test_group_tracks_dry_run_returns_planned_sources(monkeypatch):
    monkeypatch.setattr(routing, "get_bridge", lambda: "bridge")
    monkeypatch.setattr(
        routing, "safety",
        SimpleNamespace(safe_write_group=lambda *_a, **_k: {
            "dry_run": True, "planned": ["route"]
        }),
    )
    async with Client(build_server()) as client:
        preview = (await client.call_tool(
            "fl_group_tracks", {"sources": [2], "bus": 4}
        )).data
    assert preview["dry_run"] is True
    assert preview["sources"] == [2]
    assert preview["bus"] == 4
