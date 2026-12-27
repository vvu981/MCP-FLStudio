from types import SimpleNamespace

import pytest
from fastmcp import Client

from fl_studio_mcp import protocol
from fl_studio_mcp.server import build_server
from fl_studio_mcp.tools import mixing


def _named_params():
    names = [
        "Decay time", "Wet level", "High cut", "Time", "Feedback level",
        "Output wet", "Feedback cutoff", "Ratio", "Threshold", "Attack",
        "Release", "Output Level", "Style", "Auto Gain", "Comp ratio",
        "Comp threshold", "Comp attack time", "Comp release time", "Gain",
    ]
    return {
        name: {"i": index, "name": name, "v": 0.5, "s": "0.5"}
        for index, name in enumerate(names)
    }


@pytest.mark.parametrize(
    ("intent", "expected_type", "expected_freq", "expected_gain"),
    [
        ("remove_mud", "peaking", 250, -3),
        ("add_air", "high_shelf", 12000, 3),
        ("remove_harshness", "peaking", 3000, -3),
        ("add_presence", "peaking", 5000, 2.5),
        ("high_pass", "high_pass", 80, 0),
    ],
)
@pytest.mark.asyncio
async def test_eq_intents_choose_free_band_and_group_the_write(
    monkeypatch, intent, expected_type, expected_freq, expected_gain
):
    writes_seen = []
    monkeypatch.setattr(mixing, "get_bridge", lambda: object())
    monkeypatch.setattr(mixing, "_plugin_name_at", lambda *_a: "Fruity Parametric EQ 2")
    monkeypatch.setattr(
        mixing, "_scan_bands",
        lambda *_a: [{"band": 2, "free": True}] + [{"band": n, "free": False} for n in range(3, 9)],
    )
    monkeypatch.setattr(
        mixing.safety, "safe_write_group",
        lambda _bridge, **kw: writes_seen.extend(kw["writes"]) or {"after": []},
    )
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_apply_eq_intent",
            {"track": 1, "slot": 0, "intent": intent, "intensity": 0.5},
        )).data
    assert result["ok"] is True
    assert result["band"] == 2
    assert result["set"]["type"] == expected_type
    assert result["set"]["freq_hz"] == expected_freq
    assert result["set"]["gain_db"] == expected_gain
    assert len(writes_seen) == 4
    assert all(write["params"]["track"] == 1 for write in writes_seen)


@pytest.mark.asyncio
async def test_eq_intent_rejects_wrong_slot_and_explains_pro_q(monkeypatch):
    monkeypatch.setattr(mixing, "get_bridge", lambda: object())
    monkeypatch.setattr(mixing, "_plugin_name_at", lambda *_a: "FabFilter Pro-Q 4")
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_apply_eq_intent",
            {"track": 0, "slot": 1, "intent": "remove_mud"},
        )).data
    assert result["ok"] is False
    assert "Pro-Q isn't supported" in result["guidance"]


@pytest.mark.asyncio
async def test_eq_intent_reports_all_bands_busy_and_dry_run(monkeypatch):
    monkeypatch.setattr(mixing, "get_bridge", lambda: object())
    monkeypatch.setattr(mixing, "_plugin_name_at", lambda *_a: "Parametric EQ")
    monkeypatch.setattr(
        mixing, "_scan_bands",
        lambda *_a: [{"band": n, "free": False} for n in range(1, 8)],
    )
    async with Client(build_server()) as client:
        blocked = (await client.call_tool(
            "fl_apply_eq_intent",
            {"track": 1, "slot": 0, "intent": "add_air"},
        )).data
    assert blocked["ok"] is False
    assert len(blocked["bands"]) == 7

    monkeypatch.setattr(
        mixing, "_scan_bands",
        lambda *_a: [{"band": 1, "free": True}],
    )
    monkeypatch.setattr(
        mixing.safety, "safe_write_group",
        lambda *_a, **_k: {"dry_run": True, "planned": ["no write"]},
    )
    async with Client(build_server()) as client:
        preview = (await client.call_tool(
            "fl_apply_eq_intent",
            {"track": 1, "slot": 0, "intent": "high_pass"},
        )).data
    assert preview["dry_run"] is True
    assert preview["intent"] == "high_pass"


def test_eq_band_scanner_respects_filter_types_and_free_gain(monkeypatch):
    class Bridge:
        def call(self, cmd, params):
            param = params["param"]
            if cmd == protocol.CMD_PLUGIN_GET_PARAM:
                if param >= 21:
                    return {"s": "High Pass" if param == 21 else "Peaking"}
                return {"v": 0.5 if param == 0 else 0.501}
            raise AssertionError(cmd)

    bands = mixing._scan_bands(Bridge(), 1, 0)
    assert len(bands) == 7
    assert bands[0]["free"] is False
    assert bands[1]["free"] is True
    assert bands[0]["type"] == "High Pass"
    assert mixing._lerp(2, 4, -1) == 2
    assert mixing._lerp(2, 4, 2) == 4


def test_plugin_name_lookup_matches_slot_and_handles_empty_slot():
    class Bridge:
        def call(self, _cmd, _params):
            return {"slots": [{"slot": 2, "name": "Delay"}]}

    assert mixing._plugin_name_at(Bridge(), 1, 2) == "Delay"
    assert mixing._plugin_name_at(Bridge(), 1, 5) is None


def test_named_params_paged_and_full_scan(monkeypatch):
    monkeypatch.setattr(
        mixing, "fetch_all_pages",
        lambda *_a, **_k: {"params": [{"name": "a", "i": 0}, {"name": "b", "i": 1}]},
    )
    assert list(mixing._named_params(object(), 1, 0)) == ["a", "b"]

    class Bridge:
        def __init__(self):
            self.starts = []

        def call(self, cmd, params):
            assert cmd == protocol.CMD_PLUGIN_GET_PARAMS
            self.starts.append(params["start"])
            if params["start"] == 0:
                return {"params": [{"name": "a", "i": 0}], "next_start": 2}
            return {"params": [{"name": "b", "i": 1}], "next_start": 2}

    bridge = Bridge()
    assert list(mixing._named_params(bridge, 1, 0, max_index=4)) == ["a", "b"]
    assert bridge.starts == [0, 2]


@pytest.mark.parametrize(
    ("intent", "expected_ratio", "expected_threshold"),
    [
        ("heavy_vocal_compression", 6, -10),
        ("gentle_compression", 2, -6),
        ("glue_drums", 3, -8),
        ("punch", 4, -8),
    ],
)
def test_compression_targets_scale_with_intensity(intent, expected_ratio, expected_threshold):
    target = mixing._comp_target(intent, 0.5)
    assert target["ratio"] == expected_ratio
    assert target["blind_thr"] == expected_threshold


@pytest.mark.parametrize(
    ("intent", "expected"),
    [
        ("more_space", {"decay_s": 3.75, "wet_pct": 78}),
        ("tighten_reverb", {"decay_s": 1.05, "wet_pct": 52}),
        ("darker_reverb", {"high_cut": 6645}),
        ("brighter_reverb", {"high_cut": 16685}),
        ("more_reverb", {"wet_pct": 78}),
        ("less_reverb", {"wet_pct": 48}),
    ],
)
@pytest.mark.asyncio
async def test_reverb_intents_cover_each_target(monkeypatch, intent, expected):
    monkeypatch.setattr(mixing, "get_bridge", lambda: object())
    monkeypatch.setattr(mixing, "_plugin_name_at", lambda *_a: "Fruity Reeverb 2")
    monkeypatch.setattr(mixing, "_named_params", lambda *_a, **_k: _named_params())
    monkeypatch.setattr(
        mixing.safety, "safe_write_group",
        lambda *_a, **_k: {"after": [{"name": "Wet level", "s": "50%"}]},
    )
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_apply_reverb_intent",
            {"track": 1, "slot": 2, "intent": intent, "intensity": 0.5},
        )).data
    assert result["ok"] is True
    for key, value in expected.items():
        assert result["set"][key] == value
    assert result["readback"] == {"Wet level": "50%"}


@pytest.mark.parametrize(
    ("intent", "intensity", "expected_key"),
    [
        ("longer_delay", 0.5, "division_after"),
        ("shorter_delay", 0.5, "division_after"),
        ("more_feedback", 0.5, "feedback_pct"),
        ("more_feedback", 1.0, "feedback_pct"),
        ("less_feedback", 0.5, "feedback_pct"),
        ("more_delay", 0.5, "output_wet_pct"),
        ("less_delay", 0.5, "output_wet_pct"),
        ("darker_delay", 0.5, "feedback_cutoff_hz"),
        ("brighter_delay", 0.5, "feedback_cutoff_hz"),
    ],
)
@pytest.mark.asyncio
async def test_delay_intents_cover_each_parameter_and_feedback_warning(
    monkeypatch, intent, intensity, expected_key
):
    monkeypatch.setattr(mixing, "get_bridge", lambda: object())
    monkeypatch.setattr(mixing, "_plugin_name_at", lambda *_a: "Fruity Delay 3")

    def params_for_intent(*_args, **_kwargs):
        params = _named_params()
        if intent == "more_feedback" and intensity == 1:
            params["Feedback level"]["v"] = 0.9
        return params

    monkeypatch.setattr(mixing, "_named_params", params_for_intent)
    monkeypatch.setattr(
        mixing.safety, "safe_write_group",
        lambda *_a, **_k: {"after": [{"name": "Time", "s": "1/4"}]},
    )
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_apply_delay_intent",
            {"track": 1, "slot": 2, "intent": intent, "intensity": intensity},
        )).data
    assert result["ok"] is True
    assert expected_key in result["set"]
    if intent == "more_feedback" and intensity == 1:
        assert "self-oscillation risk" in result["warning"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "plugin_name", "intent", "required"),
    [
        ("fl_apply_reverb_intent", "Reeverb", "more_space", ["Decay time"]),
        ("fl_apply_delay_intent", "Delay", "longer_delay", ["Time"]),
    ],
)
async def test_effect_intents_reject_wrong_plugin_and_allow_preview(
    monkeypatch, tool_name, plugin_name, intent, required
):
    monkeypatch.setattr(mixing, "get_bridge", lambda: object())
    monkeypatch.setattr(mixing, "_plugin_name_at", lambda *_a: "Compressor")
    async with Client(build_server()) as client:
        rejected = (await client.call_tool(
            tool_name, {"track": 1, "slot": 0, "intent": intent}
        )).data
    assert rejected["ok"] is False
    assert plugin_name in rejected["error"]

    monkeypatch.setattr(mixing, "_plugin_name_at", lambda *_a: plugin_name)
    monkeypatch.setattr(mixing, "_named_params", lambda *_a, **_k: _named_params())
    monkeypatch.setattr(
        mixing.safety, "safe_write_group",
        lambda *_a, **_k: {"dry_run": True, "planned": ["preview"]},
    )
    async with Client(build_server()) as client:
        preview = (await client.call_tool(
            tool_name, {"track": 1, "slot": 0, "intent": intent}
        )).data
    assert preview["dry_run"] is True
    assert preview["plugin"] == plugin_name
    assert required


@pytest.mark.asyncio
async def test_compression_intents_cover_limiter_proc_and_level_aware_paths(monkeypatch):
    params = _named_params()
    monkeypatch.setattr(mixing, "get_bridge", lambda: object())
    plugin = {"name": "Fruity Limiter"}
    monkeypatch.setattr(mixing, "_plugin_name_at", lambda *_a: plugin["name"])
    monkeypatch.setattr(mixing, "_named_params", lambda *_a, **_k: params)
    monkeypatch.setattr(
        mixing.levels, "measure_track_level",
        lambda *_a, **_k: {"playing": True, "peak_db": -1},
    )
    writes = []
    monkeypatch.setattr(
        mixing.safety, "safe_write_group",
        lambda _bridge, **kw: writes.extend(kw["writes"]) or {"after": []},
    )
    async with Client(build_server()) as client:
        limiter = (await client.call_tool(
            "fl_apply_compression_intent",
            {"track": 1, "slot": 0, "intent": "gentle_compression"},
        )).data
    assert limiter["ok"] is True
    assert limiter["level"]["matched"] is True
    assert len(writes) == 5

    plugin["name"] = "FabFilter Pro-C 3"
    writes.clear()
    async with Client(build_server()) as client:
        proc = (await client.call_tool(
            "fl_apply_compression_intent",
            {"track": 1, "slot": 0, "intent": "glue_drums"},
        )).data
    assert proc["ok"] is True
    assert proc["set"]["style"] == "Bus"
    assert proc["level"]["chosen_threshold_db"] == -9
    assert len(writes) == 7


@pytest.mark.asyncio
async def test_compression_reports_unsupported_plugin_missing_params_and_stopped_level(monkeypatch):
    plugin = {"name": "Delay"}
    monkeypatch.setattr(mixing, "get_bridge", lambda: object())
    monkeypatch.setattr(mixing, "_plugin_name_at", lambda *_a: plugin["name"])
    monkeypatch.setattr(
        mixing,
        "safety",
        SimpleNamespace(safe_write_group=lambda *_a, **_k: {"after": []}),
    )
    async with Client(build_server()) as client:
        unsupported = (await client.call_tool(
            "fl_apply_compression_intent",
            {"track": 1, "slot": 0, "intent": "punch"},
        )).data
    assert unsupported["ok"] is False

    plugin["name"] = "Fruity Limiter"
    monkeypatch.setattr(mixing, "_named_params", lambda *_a, **_k: {})
    monkeypatch.setattr(
        mixing.levels, "measure_track_level",
        lambda *_a, **_k: {"playing": False, "peak_db": None},
    )
    async with Client(build_server()) as client:
        missing = (await client.call_tool(
            "fl_apply_compression_intent",
            {"track": 1, "slot": 0, "intent": "heavy_vocal_compression"},
        )).data
    assert missing["ok"] is False
    assert "params not found" in missing["error"]

    monkeypatch.setattr(mixing, "_named_params", lambda *_a, **_k: _named_params())
    monkeypatch.setattr(
        mixing.levels, "measure_track_level",
        lambda *_a, **_k: {"playing": False, "peak_db": None},
    )
    async with Client(build_server()) as client:
        stopped = (await client.call_tool(
            "fl_apply_compression_intent",
            {"track": 1, "slot": 0, "intent": "punch", "level_aware": True},
        )).data
        blind = (await client.call_tool(
            "fl_apply_compression_intent",
            {"track": 1, "slot": 0, "intent": "punch", "level_aware": False},
        )).data
    assert "stopped/silent" in stopped["note"]
    assert stopped["level"]["mode"] == "preset-fallback"
    assert blind["level"]["mode"] == "preset"


@pytest.mark.asyncio
async def test_get_track_level_delegates_to_shared_meter(monkeypatch):
    calls = []
    monkeypatch.setattr(mixing, "get_bridge", lambda: "bridge")
    monkeypatch.setattr(
        mixing.levels, "measure_track_level",
        lambda bridge, track, *, samples: calls.append((bridge, track, samples))
        or {"playing": False},
    )
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_get_track_level", {"track": 3, "samples": 5}
        )).data
    assert result == {"playing": False}
    assert calls == [("bridge", 3, 5)]
