import builtins
import types

import numpy as np
import pytest

from fl_studio_mcp.engines.audio import live


def _device(device_id, name, *, loopback=True, channels=2, samples=None):
    calls = []

    def record(**kwargs):
        calls.append(kwargs)
        return samples if samples is not None else np.full((kwargs["numframes"], 2), 0.5)

    return types.SimpleNamespace(
        id=device_id,
        isloopback=loopback,
        name=name,
        channels=channels,
        calls=calls,
        record=record,
    )


def test_list_loopback_devices_filters_and_sorts_devices(monkeypatch):
    second = _device("b", "Virtual output")
    first = _device("a", "Default output", channels=[0, 1])
    mic = _device("mic", "Microphone", loopback=False)
    monkeypatch.setattr(live, "_soundcard", lambda: types.SimpleNamespace(
        all_microphones=lambda **kwargs: [second, mic, first]
    ))

    assert live.list_loopback_devices() == [
        {"id": "a", "name": "Default output", "channels": 2},
        {"id": "b", "name": "Virtual output", "channels": 2},
    ]


def test_list_loopback_devices_surfaces_backend_failure(monkeypatch):
    def fail(**_kwargs):
        raise OSError("WASAPI unavailable")

    monkeypatch.setattr(live, "_soundcard", lambda: types.SimpleNamespace(all_microphones=fail))
    with pytest.raises(live.LiveAudioError, match="WASAPI unavailable"):
        live.list_loopback_devices()


def test_analyze_samples_reports_levels_spectrum_and_clipping():
    time = np.arange(live.SAMPLE_RATE) / live.SAMPLE_RATE
    tone = 0.5 * np.sin(2 * np.pi * 1000 * time)
    stereo = np.column_stack((tone, tone))
    result = live.analyze_samples(stereo)

    assert result["duration_sec"] == 1
    assert result["channel_count"] == 2
    assert result["rms_dbfs"] == pytest.approx(-9.03, abs=0.02)
    assert result["peak_dbfs"] == pytest.approx(-6.02, abs=0.02)
    assert result["crest_factor_db"] == pytest.approx(3.01, abs=0.03)
    assert result["bands_pct"]["mid"] > 99
    assert result["spectral_centroid_hz"] == pytest.approx(1000, abs=2)
    assert result["quiet_window_pct_below_minus60_dbfs"] == 0
    assert result["quiet_window_10th_percentile_dbfs"] == pytest.approx(-9.03, abs=0.02)
    assert result["assessment"] == "signal_present"
    assert result["full_scale_sample_count"] == 0

    clipped = live.analyze_samples(np.array([[1.0, -0.5], [0.2, 0.3]]))
    assert clipped["full_scale_sample_count"] == 1
    assert clipped["assessment"] == "possible_clipping"
    assert "not proof" in clipped["observations"][0]

    near_full_scale = live.analyze_samples(np.full((48000, 2), 0.95))
    assert near_full_scale["assessment"] == "low_headroom"


def test_analyze_samples_reports_silence_and_accepts_mono_input():
    silent = live.analyze_samples(np.zeros(16))
    assert silent["channel_count"] == 1
    assert silent["rms_dbfs"] is None
    assert silent["peak_dbfs"] is None
    assert silent["bands_pct"] is None
    assert silent["assessment"] == "silence_or_no_signal"
    assert silent["quiet_window_pct_below_minus60_dbfs"] == 100
    assert silent["quiet_window_10th_percentile_dbfs"] is None


@pytest.mark.parametrize(
    "samples",
    [np.empty((0, 2)), np.empty((2, 0)), np.array([[np.nan]])],
)
def test_analyze_samples_rejects_empty_or_nonfinite_input(samples):
    with pytest.raises(live.LiveAudioError):
        live.analyze_samples(samples)


def test_analyze_samples_rejects_nonpositive_sample_rate():
    with pytest.raises(ValueError, match="sample_rate must be positive"):
        live.analyze_samples(np.ones((4, 2)), sample_rate=0)


def test_capture_uses_exact_loopback_id_and_caps_duration(monkeypatch):
    device = _device("device-1", "Speaker")
    not_loopback = _device("device-2", "Mic", loopback=False)
    fake = types.SimpleNamespace(
        all_microphones=lambda **kwargs: [not_loopback, device]
    )
    monkeypatch.setattr(live, "_soundcard", lambda: fake)

    result = live.capture_and_analyze("device-1", duration_sec=2.5)
    assert device.calls == [{"numframes": 120000, "samplerate": 48000}]
    assert result["device"] == {"id": "device-1", "name": "Speaker"}
    assert result["capture_mode"] == "WASAPI loopback"
    assert result["rms_dbfs"] == pytest.approx(-6.02, abs=0.02)

    with pytest.raises(ValueError, match="between 1 and 30"):
        live.capture_and_analyze("device-1", duration_sec=31)
    with pytest.raises(ValueError, match="between 1 and 30"):
        live.capture_and_analyze("device-1", duration_sec=float("nan"))
    with pytest.raises(ValueError, match="device_id is required"):
        live.capture_and_analyze("", duration_sec=1)


def test_capture_rejects_stale_device_and_surfaces_backend_failure(monkeypatch):
    device = _device("current", "Speaker")
    monkeypatch.setattr(live, "_soundcard", lambda: types.SimpleNamespace(
        all_microphones=lambda **kwargs: [device]
    ))
    with pytest.raises(live.LiveAudioError, match="unavailable"):
        live.capture_and_analyze("stale", duration_sec=1)

    def fail(**_kwargs):
        raise OSError("device busy")

    monkeypatch.setattr(live, "_soundcard", lambda: types.SimpleNamespace(all_microphones=fail))
    with pytest.raises(live.LiveAudioError, match="device busy"):
        live.capture_and_analyze("current", duration_sec=1)


def test_optional_dependency_and_platform_errors_are_explicit(monkeypatch):
    monkeypatch.setattr(live.sys, "platform", "win32")
    original_import = builtins.__import__

    def missing_soundcard(name, *args, **kwargs):
        if name == "soundcard":
            raise ImportError("not installed")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_soundcard)
    with pytest.raises(live.LiveAudioDependencyMissing, match="audio-live"):
        live.list_loopback_devices()

    monkeypatch.setattr(live.sys, "platform", "darwin")
    with pytest.raises(live.LiveAudioUnsupported, match="Windows"):
        live.list_loopback_devices()
