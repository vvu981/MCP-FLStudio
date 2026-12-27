import json

import pytest
from fastmcp import Client, FastMCP

from fl_studio_mcp import protocol
from fl_studio_mcp.tools import resources


async def _read(server, uri):
    async with Client(server) as client:
        result = await client.read_resource(uri)
    content = result.contents[0] if hasattr(result, "contents") else result[0]
    return json.loads(content.text)


def test_resource_helpers_cover_success_error_and_truncation():
    assert resources._safe(lambda: 42) == 42
    assert resources._safe(lambda: (_ for _ in ()).throw(ValueError("bad"))) == {
        "error": "ValueError: bad",
    }
    assert resources._summary({"items": [1, 2], "total": 5}, "items", "detail") == {
        "total": 5, "items": [1, 2],
    }
    large = resources._summary({"items": list(range(81)), "total": 100}, "items", "detail_tool")
    assert large["truncated"] is True
    assert len(large["items"]) == 80
    assert "detail_tool" in large["note"]


@pytest.mark.asyncio
async def test_registered_resources_read_bridge_and_page_data(monkeypatch):
    class Bridge:
        def is_alive(self):
            return True

        def heartbeat_age(self):
            return 0.25

        def call(self, command, _params=None):
            if command == protocol.CMD_GET_PROJECT_STATE:
                return {"fl_version": "26", "tempo_bpm": 120, "playing": False}
            if command == protocol.CMD_GET_PLAY_STATE:
                return {"playing": True}
            if command == protocol.CMD_GET_SONG_POS:
                return {"bar": 3}
            if command == protocol.CMD_GET_TEMPO:
                return {"bpm": 121}
            return {"ok": True}

    bridge = Bridge()
    monkeypatch.setattr(resources, "get_bridge", lambda: bridge)
    monkeypatch.setattr(
        resources, "fetch_all_pages",
        lambda _b, command, key: {key: list(range(85)), "total": 90},
    )
    server = FastMCP("resource-test")
    resources.register(server)

    status = await _read(server, "fl://status")
    assert status == {
        "alive": True, "heartbeat_age_seconds": 0.25,
        "fl_version": "26", "tempo_bpm": 120, "playing": False,
    }
    assert await _read(server, "fl://project") == {
        "fl_version": "26", "tempo_bpm": 120, "playing": False,
    }
    assert await _read(server, "fl://transport") == {
        "playing": True, "song_position": {"bar": 3}, "tempo": {"bpm": 121},
    }
    channels = await _read(server, "fl://channels")
    assert len(channels["channels"]) == resources._CAP
    assert channels["truncated"] is True
    mixer = await _read(server, "fl://mixer")
    assert mixer["total"] == 90
    patterns = await _read(server, "fl://patterns")
    assert len(patterns["patterns"]) == resources._CAP


@pytest.mark.asyncio
async def test_resources_degrade_gracefully_when_bridge_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        resources, "get_bridge",
        lambda: (_ for _ in ()).throw(ConnectionError("offline")),
    )
    server = FastMCP("resource-error-test")
    resources.register(server)
    assert await _read(server, "fl://status") == {"error": "ConnectionError: offline"}
    assert await _read(server, "fl://transport") == {"error": "ConnectionError: offline"}
    assert await _read(server, "fl://channels") == {"error": "ConnectionError: offline"}
