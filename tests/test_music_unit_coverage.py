import pytest

from fl_studio_mcp.music import (
    chains,
    eq_curves,
    levels,
    limiter_curves,
    proc3_curves,
    reverb_delay_curves,
    vst_intents,
    vst_params,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(20, 0), (20000, 1), (0, 0), (40000, 1)],
)
def test_eq_frequency_mapping_clamps_and_round_trips(value, expected):
    normalized = eq_curves.freq_to_norm(value)
    assert normalized == pytest.approx(expected)
    assert 20 <= eq_curves.norm_to_freq(normalized) <= 20000


def test_eq_gain_width_and_filter_indices_cover_limits():
    assert eq_curves.db_to_norm(-100) == 0
    assert eq_curves.db_to_norm(0) == 0.5
    assert eq_curves.norm_to_db(2) == 18
    assert eq_curves.width_to_norm(150) == 1
    assert eq_curves.norm_to_width(-1) == 0
    assert eq_curves.eq2_band_param_index(1, "level") == 0
    assert eq_curves.eq2_band_param_index(7, "type") == 27
    with pytest.raises(ValueError, match="band must be"):
        eq_curves.eq2_band_param_index(8, "level")
    with pytest.raises(ValueError, match="which must be"):
        eq_curves.eq2_band_param_index(1, "unknown")


def test_limiter_curves_clamp_interpolate_and_preserve_downward_ratio():
    assert limiter_curves.norm_to_threshold(-1) == -60
    assert limiter_curves.threshold_to_norm(1) == 1
    assert limiter_curves.norm_to_threshold(0.525) == pytest.approx(-10.55)
    assert limiter_curves.ratio_to_norm(0.5) == 0.5
    assert limiter_curves.norm_to_ratio(0.4) == 1
    assert limiter_curves.norm_to_ratio(0.75) == pytest.approx(3.3)
    assert limiter_curves.attack_ms_to_norm(-1) == 0
    assert limiter_curves.norm_to_attack_ms(2) == 1000
    assert limiter_curves.release_ms_to_norm(3000) == 1
    assert limiter_curves.norm_to_release_ms(-1) == 0
    assert limiter_curves.knee_pct_to_norm(-200) == 0
    assert limiter_curves.norm_to_knee_pct(2) == 100
    assert limiter_curves.makeup_db_to_norm(-3) == 0.5
    assert limiter_curves.norm_to_makeup_db(2) == 18.1
    assert limiter_curves._interp(1, [(0, 0), (1, 4)], 0, 1) == 4
    assert limiter_curves._interp(0.5, [(0, 2), (0, 6), (1, 8)], 0, 1) == 7
    assert limiter_curves.norm_to_threshold(float("nan")) == 0


def test_proc3_linear_table_and_style_mappings_cover_bounds():
    assert proc3_curves.threshold_to_norm(-100) == 0
    assert proc3_curves.norm_to_threshold(2) == 0
    assert proc3_curves.knee_to_norm(100) == 1
    assert proc3_curves.norm_to_knee(-1) == 0
    assert proc3_curves.range_to_norm(-1) == 0
    assert proc3_curves.norm_to_range(2) == 60
    assert proc3_curves.mix_to_norm(100) == 0.5
    assert proc3_curves.norm_to_mix(0.5) == 100
    assert proc3_curves.makeup_db_to_norm(-12) == 0.5
    assert proc3_curves.norm_to_makeup_db(0) == -36
    assert proc3_curves.ratio_to_norm(1) == 0
    assert proc3_curves.ratio_to_norm(2) == pytest.approx(0.4)
    assert proc3_curves.norm_to_ratio(0.525) == pytest.approx(3.065)
    assert proc3_curves.norm_to_ratio(float("nan")) == 100
    assert proc3_curves.norm_to_ratio(2) == 100
    assert proc3_curves.attack_ms_to_norm(0) == 0
    assert proc3_curves.norm_to_attack_ms(2) == 250
    assert proc3_curves.release_ms_to_norm(5000) == 1
    assert proc3_curves.norm_to_release_ms(-1) == 10
    assert proc3_curves.style_to_norm(" Vocal ") == 0.75
    with pytest.raises(KeyError):
        proc3_curves.style_to_norm("not-a-style")


def test_reverb_and_delay_converters_cover_off_sentinels_and_steps():
    assert reverb_delay_curves.decay_to_norm(0) == 0
    assert reverb_delay_curves.norm_to_decay(2) == 20
    assert reverb_delay_curves.wet_to_norm(250) == 1
    assert reverb_delay_curves.norm_to_wet(-1) == 0
    assert reverb_delay_curves.roomsize_to_norm(100) == 1
    assert reverb_delay_curves.norm_to_roomsize(0) == 1
    assert reverb_delay_curves.highcut_to_norm(0) == 0
    assert reverb_delay_curves.norm_to_highcut_hz(1) is None
    assert reverb_delay_curves.norm_to_highcut_hz(0.5) == pytest.approx(11290)
    assert reverb_delay_curves.lowcut_to_norm(100) == 0.05
    assert reverb_delay_curves.lowcut_to_norm(3000) == 1
    assert reverb_delay_curves.norm_to_lowcut_hz(0) is None
    assert reverb_delay_curves.norm_to_lowcut_hz(0.5) == pytest.approx(1509.45)
    assert reverb_delay_curves.delay_pct_to_norm(150) == 1
    assert reverb_delay_curves.norm_to_delay_pct(-1) == 0
    assert reverb_delay_curves.feedback_to_norm(125) == pytest.approx(0.8)
    assert reverb_delay_curves.feedback_to_norm(125, allow_oscillation=True) == 1
    assert reverb_delay_curves.norm_to_feedback(2) == 125
    assert reverb_delay_curves.norm_to_cutoff_hz(-1) == 270
    assert reverb_delay_curves.norm_to_cutoff_hz(2) == 21985
    assert reverb_delay_curves.norm_to_cutoff_hz(0.275) == pytest.approx(561.85)
    assert reverb_delay_curves.cutoff_hz_to_norm(100) == 0
    assert reverb_delay_curves.cutoff_hz_to_norm(30000) == 1
    assert reverb_delay_curves.cutoff_hz_to_norm(561.85) == pytest.approx(0.275)
    assert reverb_delay_curves.norm_to_cutoff_hz(float("nan")) == 21985
    assert reverb_delay_curves.cutoff_hz_to_norm(float("nan")) == 1
    assert reverb_delay_curves.division_norm("1/4") == 0.25
    assert reverb_delay_curves.nearest_division_norm("1/8") == 0.125
    assert reverb_delay_curves.nearest_division_index(0.3) == 2
    assert reverb_delay_curves.step_division(0, -4) == ("1/16", 1 / 16)
    assert reverb_delay_curves.step_division(0.99, 2) == ("1/1", 1)
    with pytest.raises(ValueError, match="unknown division"):
        reverb_delay_curves.division_norm("triplet")


def test_vst_intents_select_best_param_and_clamp_relative_targets():
    assert vst_intents.resolve_intent(" BRIGHTER ")["direction"] == 1
    assert vst_intents.resolve_intent(None) is None
    assert vst_intents.list_intents() == sorted(vst_intents.INTENTS)
    params = [
        {"name": "Cutoff Env Amount", "i": 0},
        {"name": "Cutoff", "i": 2},
        {"name": "Cutoff", "i": 1},
        {"name": "Unrelated", "i": 0},
    ]
    assert vst_intents.pick_param(params, ("cutoff",)) == params[2]
    assert vst_intents.pick_param(None, ("cutoff",)) is None
    assert vst_intents.relative_target(20, {"mode": "mul", "direction": 1}, 1, (0, 100)) == 60
    assert vst_intents.relative_target(
        20, {"mode": "mul", "direction": -1}, 1, (0, 100)
    ) == pytest.approx(20 / 3)
    assert vst_intents.relative_target(20, {"mode": "frac", "direction": 1}, 0.5, (0, 40)) == 40
    assert vst_intents.relative_target(20, {"mode": "frac", "direction": -1}, 1, (0, 40)) == 0
    assert vst_intents.relative_target(5, {"mode": "frac"}, 2, (10, 0)) == 10


def test_vst_params_group_by_priority_and_classify_exposure():
    params = [
        {"name": "LFO Attack"},
        {"name": "Filter Cutoff"},
        {"name": "Osc Waveform"},
        {"name": "Master Volume"},
        {"name": "Mystery"},
        "Delay",
    ]
    grouped = vst_params.group_params_by_role(params)
    assert grouped["lfo"] == [params[0]]
    assert grouped["filter"] == [params[1]]
    assert grouped["oscillator"] == [params[2]]
    assert grouped["amp"] == [params[3]]
    assert grouped["other"] == [params[4]]
    assert grouped["fx"] == [params[5]]
    assert vst_params.group_params_by_role(None) == {}
    assert vst_params.is_generic_name(" Param 12 ")
    assert vst_params.is_generic_name("P3")
    assert vst_params.is_generic_name("CC4")
    assert vst_params.is_generic_name(None)
    assert not vst_params.is_generic_name("Filter Cutoff")
    assert vst_params.classify_param_exposure([])["tier"] == "empty"
    assert vst_params.classify_param_exposure(
        [{"name": "Cutoff", "s": "200 Hz"}, {"name": "Attack", "s": "4 ms"}]
    )["tier"] == "full"
    assert vst_params.classify_param_exposure(
        [{"name": "Cutoff"}, {"name": "Attack", "s": ""}]
    )["tier"] == "partial"
    assert vst_params.classify_param_exposure(
        [{"name": "Param 1", "s": "0"}, {"name": "P2"}]
    )["tier"] == "opaque"


def test_chain_planner_matches_loaded_plugins_and_reports_missing_roles():
    assert chains.available() == sorted(chains.RECIPES)
    assert set(chains.describe()) == set(chains.RECIPES)
    unknown = chains.plan_chain("unknown", [])
    assert unknown["ok"] is False
    assert unknown["available"] == chains.available()

    plan = chains.plan_chain(
        "VOCAL",
        [
            {"name": "Fruity Parametric EQ 2", "slot": 0},
            {"name": "FabFilter Pro-C", "index": 1},
            {"name": "Fruity Reeverb 2", "slot": 3},
        ],
    )
    assert plan["ok"] is True
    assert plan["chain_type"] == "vocal"
    assert plan["steps"][0]["tool"] == "fl_apply_eq_intent"
    assert plan["steps"][1]["slot"] == 1
    assert plan["missing"] == []
    missing = chains.plan_chain("bass", [{"name": "Unrelated"}])
    assert missing["steps"] == []
    assert len(missing["missing"]) == 2


def test_level_measurements_filter_silence_and_isolate_read_errors(monkeypatch):
    monkeypatch.setattr(levels.time, "sleep", lambda _delay: None)
    assert levels.peak_to_db(None) is None
    assert levels.peak_to_db(0) is None
    assert levels.peak_to_db(1) == 0

    class Bridge:
        def __init__(self):
            self.values = iter([None, 0.00001, 0.5, 1.0])

        def call(self, _command, _params):
            return {"peak_max": next(self.values)}

    measured = levels.measure_track_level(Bridge(), 2, samples=4, interval_ms=-1)
    assert measured["playing"] is True
    assert measured["n_reads"] == 3
    assert measured["peak_db"] == 0
    silence = levels.measure_track_level(Bridge(), 2, samples=0)
    assert silence["playing"] is False
    assert silence["n_reads"] == 0

    class UnstableBridge:
        def call(self, _command, params):
            if params["track"] == 1:
                raise OSError("track disappeared")
            return {"peak_max": 0.5}

    multiple = levels.measure_many(UnstableBridge(), [1, 2], samples=1)
    assert multiple[1]["playing"] is False
    assert multiple[2]["playing"] is True
    assert multiple[2]["peak_lin"] == 0.5
    assert levels.measure_many(Bridge(), [], samples=0) == {}
