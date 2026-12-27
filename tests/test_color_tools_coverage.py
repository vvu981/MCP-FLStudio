import pytest
from fastmcp import Client, FastMCP

from fl_studio_mcp import protocol
from fl_studio_mcp.tools import color


async def _call(name, args=None):
    server = FastMCP("color-test")
    color.register(server)
    async with Client(server) as client:
        result = await client.call_tool(name, args or {})
    return result.data


def test_color_parsing_and_target_helpers(monkeypatch):
    assert color.parse_color(None) is None
    assert color.parse_color("  BLUE ") == (33, 150, 243)
    assert color.parse_color("#F0A") == (255, 0, 170)
    assert color.parse_color("33a1ff") == (51, 161, 255)
    assert color.parse_color("##bad") is None
    assert color._before_int({"color": {"int": 7}}) == 7
    assert color._before_int({"color": None}) == 0
    assert color._before_int(None) == 0

    def pages(_bridge, command, _key):
        if command == protocol.CMD_MIXER_LIST_TRACKS:
            return {"tracks": [{"i": 0, "name": None}, {"index": 2, "name": "Bass"}]}
        return {"channels": [{"i": 0, "name": "Kick"}, {"index": 4, "name": None}]}

    monkeypatch.setattr(color, "fetch_all_pages", pages)
    assert color._mixer_tracks(None) == [
        {"index": 0, "name": ""}, {"index": 2, "name": "Bass"},
    ]
    assert color._rack_channels(None) == [
        {"index": 0, "name": "Kick"}, {"index": 4, "name": ""},
    ]
    channels = color._rack_channels(None)
    assert color._resolve_channels(channels, [0, "kick"]) == {0}
    assert color._resolve_channels(channels, [4]) == {4}


@pytest.mark.asyncio
async def test_track_color_guards_and_transaction(monkeypatch):
    assert (await _call("fl_set_track_color", {"color": "invisible"}))["ok"] is False
    missing_target = await _call("fl_set_track_color", {"color": "red"})
    assert missing_target["error"].startswith("give a category")

    monkeypatch.setattr(color, "get_bridge", lambda: "bridge")
    monkeypatch.setattr(
        color, "fetch_all_pages",
        lambda *_a: {"tracks": [{"i": 0, "name": "Master"}, {"i": 1, "name": "Kick"}]},
    )
    no_match = await _call("fl_set_track_color", {"color": "red", "category": "bass"})
    assert no_match["error"] == "no tracks matched"

    calls = []
    monkeypatch.setattr(color.safety, "safe_write_group", lambda _b, **kw: calls.append(kw))
    result = await _call("fl_set_track_color", {"color": "#F0A", "tracks": [1]})
    assert result["ok"] is True and result["rgb"] == [255, 0, 170]
    assert calls[-1]["writes"][0]["params"] == {"track": 1, "r": 255, "g": 0, "b": 170}
    assert calls[-1]["writes"][0]["restore"]({"color": {"int": 9}})["params"] == {
        "track": 1, "color": 9,
    }

    monkeypatch.setattr(
        color.safety, "safe_write_group",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("refused")),
    )
    failed = await _call("fl_set_track_color", {"color": "blue", "tracks": [1]})
    assert failed == {"ok": False, "error": "RuntimeError: refused"}


@pytest.mark.asyncio
async def test_channel_color_guards_and_transaction(monkeypatch):
    invalid = await _call("fl_set_channel_color", {"color": "not-a-color"})
    assert invalid["ok"] is False and "unknown color" in invalid["error"]
    assert (await _call("fl_set_channel_color", {"color": "red"}))["error"].startswith(
        "give a channels list"
    )
    monkeypatch.setattr(color, "get_bridge", lambda: "bridge")
    monkeypatch.setattr(
        color, "fetch_all_pages",
        lambda *_a: {"channels": [{"i": 0, "name": "Kick"}]},
    )
    no_match = await _call("fl_set_channel_color", {"color": "blue", "channels": ["bass"]})
    assert no_match["error"] == "no channels matched"

    writes = []
    monkeypatch.setattr(
        color.safety, "safe_write_group", lambda _b, **kw: writes.extend(kw["writes"])
    )
    result = await _call("fl_set_channel_color", {"color": "blue", "channels": [0]})
    assert result["ok"] is True and result["channels"] == [0]
    assert writes[0]["params"] == {"channel": 0, "r": 33, "g": 150, "b": 243}
    assert writes[0]["restore"]({"color": {"int": 5}})["params"] == {
        "channel": 0, "color": 5,
    }

    monkeypatch.setattr(
        color.safety, "safe_write_group",
        lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("failed")),
    )
    failed = await _call("fl_set_channel_color", {"color": "red", "channels": [0]})
    assert failed == {"ok": False, "error": "ValueError: failed"}


@pytest.mark.asyncio
async def test_color_read_tools_forward_exact_commands(monkeypatch):
    class Bridge:
        def __init__(self):
            self.calls = []

        def call(self, command, params):
            self.calls.append((command, params))
            return {"color": {"int": 10}}

    bridge = Bridge()
    monkeypatch.setattr(color, "get_bridge", lambda: bridge)
    assert await _call("fl_get_channel_color", {"channel": 3}) == {"color": {"int": 10}}
    assert await _call("fl_get_track_color", {"track": 4}) == {"color": {"int": 10}}
    assert bridge.calls == [
        (protocol.CMD_CHANNEL_GET_COLOR, {"channel": 3}),
        (protocol.CMD_MIXER_GET_COLOR, {"track": 4}),
    ]
