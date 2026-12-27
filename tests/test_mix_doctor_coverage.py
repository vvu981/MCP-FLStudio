import time

import pytest

from fl_studio_mcp import connection, protocol
from fl_studio_mcp.music import mix_doctor as md


def _track(index, name, *, peak=-20.0, fader=-6.0, plugins=None, routes=None,
           mute=False, vol_norm=0.5):
    return {
        "index": index,
        "name": name,
        "peak_db": peak,
        "peak_max": 10 ** (peak / 20) if peak is not None else None,
        "vol_db": fader,
        "vol_norm": vol_norm,
        "plugins": plugins or [],
        "routes_to": routes or [],
        "mute": mute,
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, None), (0, None), (-1, None), (1, 0), (0.5, pytest.approx(-6.0206, abs=1e-3))],
)
def test_small_mix_doctor_converters(value, expected):
    assert md.lin_to_db(value) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("-3.5 dB", -3.5), ("+2 dB", 2), ("noise", None), ("", None), ("-1.25KHZ", None)],
)
def test_parse_db_display_values(text, expected):
    assert md._parse_db(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("2.4 kHz", 2400), ("250 Hz", 250), ("no frequency", None), ("-3 hz", -3)],
)
def test_parse_hz_display_values(text, expected):
    assert md._parse_hz(text) == expected


@pytest.mark.parametrize(
    ("hz", "expected"),
    [(None, None), (0, None), (-1, None), (31.25, 0), (125, 2)],
)
def test_octave_bucket(hz, expected):
    assert md._octave_bucket(hz) == expected


def test_fetch_params_bounded_stops_for_non_advancing_cursor_and_cap():
    class Bridge:
        def __init__(self, pages):
            self.pages = iter(pages)
            self.calls = []

        def call(self, cmd, params):
            self.calls.append((cmd, params))
            return next(self.pages)

    protocol_obj = type("Protocol", (), {"CMD_PLUGIN_GET_PARAMS": "params"})
    repeated = Bridge([{"params": [{"name": "a"}], "next_start": 0}])
    assert md._fetch_params_bounded(repeated, protocol_obj, 2, 1, 10) == [{"name": "a"}]
    assert len(repeated.calls) == 1

    capped = Bridge([
        {"params": [{"name": "a"}, {"name": "b"}], "next_start": 2},
        {"params": [{"name": "c"}], "next_start": None},
    ])
    assert md._fetch_params_bounded(capped, protocol_obj, 2, 1, 2) == [
        {"name": "a"}, {"name": "b"}
    ]
    assert len(capped.calls) == 1

    finished = Bridge([{"params": [{"name": "last"}]}])
    assert md._fetch_params_bounded(finished, protocol_obj, 0, 0, 10) == [{"name": "last"}]


def test_gather_snapshot_uses_playing_peaks_and_bounded_plugin_data(monkeypatch):
    tracks = [
        {"i": 0, "name": "Master", "vol_db": 0, "vol_norm": 1},
        {"i": 1, "name": "Lead", "vol_db": -4, "pan": 0.1},
    ]
    pages = {
        protocol.CMD_MIXER_LIST_TRACKS: {"tracks": tracks},
        protocol.CMD_MIXER_GET_ROUTING_ALL: {
            "routing": [{"i": 1, "routes_to": [{"dst": 2}]}]
        },
    }
    monkeypatch.setattr(connection, "fetch_all_pages", lambda _b, cmd, _k: pages[cmd])
    monkeypatch.setattr(
        "fl_studio_mcp.music.levels.measure_many",
        lambda *_a: {
            0: {"peak_lin": 0.5, "peak_db": -6.0, "avg_db": -8.0, "n_reads": 3},
            1: {"peak_lin": 0.25, "peak_db": -12.0, "avg_db": -14.0, "n_reads": 3},
        },
    )

    class Bridge:
        def call(self, cmd, params=None):
            if cmd == protocol.CMD_GET_PROJECT_STATE:
                return {"playing": True}
            if cmd == protocol.CMD_PLUGIN_LIST:
                return (
                    {"slots": [{"slot": 2, "name": "Parametric EQ"}]}
                    if params["track"] == 1 else {}
                )
            if cmd == protocol.CMD_PLUGIN_GET_PARAMS:
                return {"params": [{"name": "Band 1"}], "next_start": None}
            raise AssertionError(cmd)

    snap = md.gather_snapshot(Bridge(), peak_samples=4, peak_interval_ms=50, param_cap=1)
    assert snap["playing"] is True
    assert snap["levels_valid"] is True
    assert snap["peak_window"]["source"] == "sustained_200ms"
    assert snap["tracks"][1]["peak_db"] == -12
    assert snap["tracks"][1]["peak_reads"] == 3
    assert snap["tracks"][1]["plugins"] == [
        {"slot": 2, "name": "Parametric EQ", "params": [{"name": "Band 1"}]}
    ]
    assert snap["tracks"][1]["routes_to"] == [{"dst": 2}]
    assert snap["gather_errors"] == []


def test_gather_snapshot_override_skips_live_peaks_and_optional_params(monkeypatch):
    monkeypatch.setattr(
        connection, "fetch_all_pages",
        lambda _b, _cmd, key: {"tracks": [{"i": 3, "name": "Bass"}]} if key == "tracks"
        else {"routing": []},
    )

    class Bridge:
        def call(self, cmd, _params=None):
            if cmd == protocol.CMD_GET_PROJECT_STATE:
                return {"playing": False}
            if cmd == protocol.CMD_PLUGIN_LIST:
                return {"slots": [{"index": 4, "name": "Compressor"}, {"name": "No slot"}]}
            raise AssertionError("unexpected call: " + cmd)

    snap = md.gather_snapshot(
        Bridge(), with_params=False, peaks_override={3: 0.0, 7: 0.5}, max_tracks=1
    )
    assert snap["levels_valid"] is True
    assert snap["peak_window"]["source"] == "watch"
    assert snap["tracks"][0]["peak_db"] is None
    assert snap["tracks"][0]["plugins"] == [
        {"slot": 4, "name": "Compressor"}, {"slot": None, "name": "No slot"}
    ]


def test_gather_snapshot_records_failures_and_continues(monkeypatch):
    def pages(_bridge, cmd, key):
        if key == "tracks":
            return {"tracks": [{"i": 1, "name": "Vocal"}]}
        raise OSError("routing unavailable")

    monkeypatch.setattr(connection, "fetch_all_pages", pages)
    monkeypatch.setattr(
        "fl_studio_mcp.music.levels.measure_many",
        lambda *_a: (_ for _ in ()).throw(RuntimeError("meters unavailable")),
    )

    class Bridge:
        def call(self, cmd, _params=None):
            if cmd == protocol.CMD_GET_PROJECT_STATE:
                return {"playing": True}
            if cmd == protocol.CMD_PLUGIN_LIST:
                raise OSError("plugin list unavailable")
            raise AssertionError(cmd)

    snap = md.gather_snapshot(Bridge())
    assert snap["playing"] is True
    assert snap["tracks"][0]["plugins"] == []
    assert len(snap["gather_errors"]) == 3
    assert any("measure_many -> RuntimeError" in error for error in snap["gather_errors"])
    assert any("mixer_get_routing_all -> OSError" in error for error in snap["gather_errors"])


def test_diagnosis_clipping_headroom_and_peak_imbalance():
    tracks = [
        _track(0, "Master", peak=0.2),
        _track(1, "Kick", peak=0.5, plugins=[{"name": "EQ"}]),
        _track(2, "Snare", peak=-10, plugins=[{"name": "EQ"}]),
        _track(3, "Pad", peak=-15, plugins=[{"name": "EQ"}]),
        _track(4, "Muted", peak=0, mute=True, plugins=[{"name": "EQ"}]),
    ]
    result = md.diagnose({"playing": True, "levels_valid": True, "tracks": tracks})
    rules = [item["rule"] for item in result["findings"]]
    assert rules.count("clipping") == 3
    assert "headroom" in rules
    assert "imbalance" in rules
    assert result["summary"]["high"] == 4
    assert result["findings"][0]["severity"] == "high"
    assert result["notes"] == []


def test_diagnosis_skips_level_rules_when_stopped_but_keeps_fader_balance():
    tracks = [
        _track(1, "Lead", peak=0, fader=6),
        _track(2, "Pad", peak=-5, fader=-6),
        _track(3, "Strings", peak=-6, fader=-8),
    ]
    result = md.diagnose({"playing": False, "tracks": tracks})
    assert not any(f["rule"] in ("clipping", "headroom") for f in result["findings"])
    assert any(f["rule"] == "imbalance" and "fader" in f["evidence"]
               for f in result["findings"])
    assert result["notes"]


def test_diagnosis_identifies_hpf_and_ungrouped_family_but_skips_exempt_tracks():
    tracks = [
        _track(1, "Lead Vocal", plugins=[{"name": "Compressor"}]),
        _track(2, "Bass 808", plugins=[]),
        _track(3, "Drum Bus", plugins=[]),
        _track(4, "Kick", plugins=[]),
        _track(5, "Vocal Double", plugins=[{"name": "EQ"}]),
        _track(6, "Insert 9", peak=-80, routes=[{"dst": 0}]),
    ]
    findings = md.diagnose({"playing": False, "tracks": tracks})["findings"]
    assert [f["track"] for f in findings if f["rule"] == "missing_hpf"] == ["Lead Vocal"]
    group = next(f for f in findings if f["rule"] == "ungrouped")
    assert group["proposed_fix"]["args"]["tracks"] == [1, 5]
    assert md._is_used(tracks[-1]) is False
    assert md._is_used(_track(9, "Custom name", peak=-80)) is True
    assert md._is_used(_track(10, "Insert 10", peak=-80, routes=[{"dst": 3}])) is True
    assert md._is_used(_track(11, "Insert 11", peak=-40)) is True


def test_eq_boost_parser_and_clash_detection_are_conservative():
    params = [
        {"name": "Band 1 Level", "s": "+4 dB"},
        {"name": "Band 1 Frequency", "s": "2.4 kHz"},
        {"name": "Band 2 Gain", "s": "2 dB"},
        {"name": "Band 2 Frequency", "s": "250 Hz"},
        {"name": "Frequency", "s": "300 Hz"},
        {"name": "Band 3 Level", "s": "not dB"},
        {"name": "Band 4 Level", "s": "5 dB"},
    ]
    assert md._eq_boosted_bands(params) == [{"band": 1, "gain": 4.0, "freq": 2400.0}]
    tracks = [
        _track(1, "Pad", plugins=[{"name": "Parametric EQ", "params": params}]),
        _track(2, "Synth", plugins=[{"name": "Parametric EQ", "params": [
            {"name": "Band 1 Gain", "s": "5 dB"},
            {"name": "Band 1 Freq", "s": "2.5 kHz"},
        ]}]),
    ]
    findings = md.rule_eq_clash(tracks)
    assert len(findings) == 1
    assert findings[0]["rule"] == "eq_clash"


def test_plan_fixes_creates_source_trim_and_safe_group_proposals():
    tracks = [
        _track(0, "Master", peak=1, fader=0),
        _track(1, "Kick", peak=2, fader=-3, plugins=[{"name": "EQ"}]),
        _track(2, "Kick Layer", peak=-10, fader=-8),
        _track(3, "Lead", peak=-10, fader=-6),
    ]
    result = md.plan_fixes({"playing": True, "levels_valid": True, "tracks": tracks})
    trims = [p for p in result["plans"] if p["kind"] == "trim_volume"]
    groups = [p for p in result["plans"] if p["kind"] == "group"]
    assert trims[0]["track"] == 1
    assert trims[0]["target_fader_db"] == pytest.approx(-8)
    assert all(p["track"] != 0 for p in trims)
    assert groups and groups[0]["actionable"] is False
    assert any("NOT the Master" in note for note in result["notes"])


def test_gain_stage_handles_tracks_in_and_out_of_band_and_master_alternative():
    tracks = [
        _track(0, "Master", peak=-1, fader=0),
        _track(1, "Too loud", peak=-2, fader=-4),
        _track(2, "Too quiet", peak=-20, fader=-2),
        _track(3, "In band", peak=-9, fader=-6),
        _track(4, "Muted", peak=-1, fader=0, mute=True),
        _track(5, "No level", peak=None, fader=-3),
        _track(6, "No fader", peak=-2, fader=None),
        _track(7, "Insert 8", peak=-80, fader=0),
    ]
    result = md.gain_stage_plan({"tracks": tracks})
    plans = result["plans"]
    assert [p["track"] for p in plans] == [1, 2, 0]
    assert plans[0]["target_fader_db"] == pytest.approx(-11)
    assert plans[1]["target_fader_db"] == pytest.approx(9)
    assert plans[2]["alternative"] is True
    assert result["band"] == [-12, -6]
    assert any("alternative" in note.lower() for note in result["notes"])

    healthy = md.gain_stage_plan({"tracks": [_track(0, "Master", peak=-5, fader=0)]})
    assert healthy["plans"] == []
    assert any("healthy" in note for note in healthy["notes"])


def test_mix_band_balance_ignores_master_muted_and_silent_and_sums_energy():
    result = md.mix_band_balance({"tracks": [
        _track(0, "Master", peak=0),
        _track(1, "Kick", peak=-6),
        _track(2, "Hi Hat", peak=-6),
        _track(3, "Pad", peak=-6),
        _track(4, "Muted kick", peak=0, mute=True),
        _track(5, "Silent", peak=None),
    ]})
    assert result["tracks"] == {"low": ["Kick"], "mid": ["Pad"], "high": ["Hi Hat"]}
    assert result["bands_pct"] == {"low": 33.3, "mid": 33.3, "high": 33.3}
    assert "NOT FL output spectrum" in result["method"]


def test_peak_watcher_retains_running_max_and_status():
    watcher = md.PeakWatcher()
    values = iter([0.2, 0.8, None, 0.5])

    class Bridge:
        def call(self, _cmd, _params):
            value = next(values)
            if value is None:
                raise OSError("temporary meter error")
            return {"peak_max": value}

    started = watcher.start(Bridge(), [1], interval_ms=5, max_seconds=1)
    assert started == {"ok": True, "watching": 1, "interval_ms": 5}
    assert watcher.start(Bridge(), [1]) == {"ok": False, "error": "a watch is already running"}
    deadline = time.monotonic() + 1
    while watcher.status()["reads"] < 2 and time.monotonic() < deadline:
        time.sleep(0.005)
    peaks, reads, elapsed = watcher.stop()
    assert peaks[1] == pytest.approx(0.8)
    assert reads >= 2
    assert elapsed >= 0
    assert watcher.last_max() == peaks
    assert watcher.status()["running"] is False
