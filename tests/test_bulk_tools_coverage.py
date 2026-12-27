import pytest
from fastmcp import Client, FastMCP

from fl_studio_mcp import protocol
from fl_studio_mcp.tools import bulk

TRACKS = [
    {"i": 0, "name": "Master"},
    {"i": 1, "name": "Kick", "mute": False, "solo": False},
    {"i": 2, "name": "Bass", "mute": False, "solo": True},
    {"i": 3, "name": "Lead vocal", "mute": True, "solo": False},
]


async def _call(name, args=None):
    server = FastMCP("bulk-test")
    bulk.register(server)
    async with Client(server) as client:
        result = await client.call_tool(name, args or {})
    return result.data


def test_tracks_targets_and_restore_write_shapes(monkeypatch):
    monkeypatch.setattr(
        bulk, "fetch_all_pages",
        lambda *_args: {"tracks": TRACKS},
    )
    assert bulk._tracks(object()) == [
        {"index": 0, "name": "Master", "mute": False, "solo": False},
        {"index": 1, "name": "Kick", "mute": False, "solo": False},
        {"index": 2, "name": "Bass", "mute": False, "solo": True},
        {"index": 3, "name": "Lead vocal", "mute": True, "solo": False},
    ]
    assert bulk.resolve_targets(bulk._tracks(object()), "bass") == {2}
    assert bulk.resolve_targets(bulk._tracks(object()), "not-a-role") == set()
    assert bulk.resolve_targets(bulk._tracks(object()), names=[1, "vocal", 0]) == {1, 3}
    writes = bulk._mute_writes([3, 1], True)
    assert [write["params"]["track"] for write in writes] == [1, 3]
    assert writes[0]["restore"]({"mute": False}) == {
        "command": protocol.CMD_MIXER_SET_MUTE,
        "params": {"track": 1, "state": False},
    }


@pytest.mark.asyncio
async def test_bulk_tools_argument_and_match_guards(monkeypatch):
    monkeypatch.setattr(bulk, "get_bridge", lambda: object())
    monkeypatch.setattr(bulk, "fetch_all_pages", lambda *_args: {"tracks": TRACKS})
    assert (await _call("fl_solo_tracks"))["error"] == "give a category or a tracks list"
    assert (await _call("fl_mute_tracks"))["error"] == "give a category or a tracks list"
    no_match = await _call("fl_solo_tracks", {"category": "unknown"})
    assert no_match["error"] == "no tracks matched"
    assert no_match["category"] == "unknown"


@pytest.mark.asyncio
async def test_bulk_solo_mutes_complement_and_reports_group_failure(monkeypatch):
    monkeypatch.setattr(bulk, "get_bridge", lambda: "bridge")
    monkeypatch.setattr(bulk, "fetch_all_pages", lambda *_args: {"tracks": TRACKS})
    captured = []
    monkeypatch.setattr(
        bulk.safety, "safe_write_group",
        lambda _b, **kw: captured.append(kw),
    )
    isolated = await _call("fl_solo_tracks", {"category": "bass"})
    assert isolated["ok"] is True
    assert isolated["kept"] == [2]
    assert isolated["muted"] == [1]
    assert captured[-1]["tool"] == "bulk_solo"
    assert captured[-1]["writes"][0]["params"] == {"track": 1, "state": True}

    monkeypatch.setattr(
        bulk.safety, "safe_write_group",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("rollback failed")),
    )
    failed = await _call("fl_solo_tracks", {"tracks": [2]})
    assert failed == {"ok": False, "error": "RuntimeError: rollback failed"}


@pytest.mark.asyncio
async def test_bulk_mute_already_muted_and_write_paths(monkeypatch):
    monkeypatch.setattr(bulk, "get_bridge", lambda: "bridge")
    monkeypatch.setattr(bulk, "fetch_all_pages", lambda *_args: {"tracks": TRACKS})
    calls = []
    monkeypatch.setattr(
        bulk.safety, "safe_write_group", lambda _b, **kw: calls.append(kw)
    )
    result = await _call("fl_mute_tracks", {"tracks": ["Kick", "vocal"]})
    assert result["ok"] is True and result["muted"] == [1]
    assert calls[-1]["tool"] == "bulk_mute"
    already = await _call("fl_mute_tracks", {"tracks": ["vocal"]})
    assert already["ok"] is True and already["muted"] == []

    monkeypatch.setattr(
        bulk.safety, "safe_write_group",
        lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("unsafe")),
    )
    failed = await _call("fl_mute_tracks", {"tracks": ["Kick"]})
    assert failed == {"ok": False, "error": "ValueError: unsafe"}


@pytest.mark.asyncio
async def test_clear_mute_solo_noop_success_and_failure(monkeypatch):
    monkeypatch.setattr(bulk, "get_bridge", lambda: "bridge")
    tracks = {"tracks": [
        {"i": 0, "name": "Master"},
        {"i": 1, "name": "Kick", "mute": False, "solo": False},
    ]}
    monkeypatch.setattr(bulk, "fetch_all_pages", lambda *_args: tracks)
    noop = await _call("fl_clear_mute_solo")
    assert noop["ok"] and noop["cleared"] == 0

    tracks["tracks"] = TRACKS
    writes = []
    monkeypatch.setattr(
        bulk.safety, "safe_write_group", lambda _b, **kw: writes.extend(kw["writes"])
    )
    cleared = await _call("fl_clear_mute_solo")
    assert cleared == {"ok": True, "cleared": 2}
    assert {write["command"] for write in writes} == {
        protocol.CMD_MIXER_SET_MUTE, protocol.CMD_MIXER_SET_SOLO,
    }
    assert writes[0]["restore"]({"solo": True})["params"] == {
        "track": 2, "state": True,
    }
    assert writes[1]["restore"]({"mute": True})["params"] == {
        "track": 3, "state": True,
    }

    monkeypatch.setattr(
        bulk.safety, "safe_write_group",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("write denied")),
    )
    failed = await _call("fl_clear_mute_solo")
    assert failed == {"ok": False, "error": "RuntimeError: write denied"}
