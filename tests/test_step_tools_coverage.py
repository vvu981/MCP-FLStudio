import pytest
from fastmcp import Client, FastMCP

from fl_studio_mcp import protocol
from fl_studio_mcp.tools import steps


async def _call(name, args=None):
    server = FastMCP("steps-test")
    steps.register(server)
    async with Client(server) as client:
        result = await client.call_tool(name, args or {})
    return result.data


def test_parse_steps_patterns_sets_and_bad_indices():
    assert steps.parse_steps(pattern="x..1 | X", length=4) == ([0, 3, 4], 5)
    assert steps.parse_steps(steps=[3, 1, 3], length=4) == ([1, 3], 4)
    assert steps.parse_steps(length=2) == ([], 2)
    with pytest.raises(ValueError, match="outside"):
        steps.parse_steps(steps=[4], length=4)


@pytest.mark.asyncio
async def test_step_grid_read_and_write_tools(monkeypatch):
    class Bridge:
        def __init__(self):
            self.calls = []

        def call(self, command, params):
            self.calls.append((command, params))
            if command == protocol.CMD_CHANNEL_GET_GRID:
                return {"steps": [0, 2]}
            return {"steps": params["steps"]}

    bridge = Bridge()
    monkeypatch.setattr(steps, "get_bridge", lambda: bridge)
    read = await _call("fl_get_step_grid", {"channel": 1, "length": 4})
    assert read["pattern_string"] == "x.x."
    assert bridge.calls[0] == (
        protocol.CMD_CHANNEL_GET_GRID, {"channel": 1, "length": 4},
    )

    invalid = await _call("fl_set_step_grid", {"channel": 1, "steps": [17], "length": 16})
    assert invalid["ok"] is False and "outside" in invalid["error"]
    monkeypatch.setattr(
        steps.safety, "safe_write",
        lambda bridge_arg, **kwargs: {"ok": True, "scope": kwargs["scope"]},
    )
    saved = await _call("fl_set_step_grid", {"channel": 1, "pattern": "x..x"})
    assert saved["ok"] is True
    assert saved["scope"] == "grid:1:16"
