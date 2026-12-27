import sys
from types import SimpleNamespace

import numpy as np
import pytest

from fl_studio_mcp.music import drums


def _stub_filter_dependencies(monkeypatch):
    signal = SimpleNamespace(
        butter=lambda *_args, **_kwargs: object(),
        sosfilt=lambda _sos, audio: audio,
    )
    monkeypatch.setitem(sys.modules, "scipy", SimpleNamespace(signal=signal))
    monkeypatch.setitem(sys.modules, "scipy.signal", signal)


@pytest.mark.parametrize(
    ("low", "body", "high", "decay", "expected"),
    [
        (0.0, 0.0, 0.6, 149, drums.HIHAT),
        (0.0, 0.0, 0.6, 150, drums.OPEN_HAT),
        (0.46, 0.0, 0.0, 0, drums.KICK),
        (0.1, 0.15, 0.0, 0, drums.SNARE),
        (0.1, 0.14, 0.0, 0, drums.CLAP),
    ],
)
def test_classify_selects_drum_from_energy_and_decay(low, body, high, decay, expected):
    assert drums.classify(low, body, high, decay) == expected


def test_decay_and_attack_handle_empty_and_refine_short_signals():
    assert drums._decay_ms(np.zeros(20), 10, 10, 1000) == 0.0
    assert drums._decay_ms(np.r_[1.0, np.zeros(999)], 0, 1000, 1000) > 0
    assert drums._attack(np.ones(4), 2, 0, 1000) == 2
    refined = drums._attack(np.r_[np.zeros(40), np.ones(60)], 80, 0, 1000)
    assert 20 <= refined <= 80


def test_beat_offset_returns_zero_without_enough_beats_and_finds_phase(monkeypatch):
    fake_librosa = SimpleNamespace(
        beat=SimpleNamespace(
            beat_track=lambda **_kwargs: (120, np.array([0.0, 0.5, 1.0]))
        )
    )
    monkeypatch.setitem(sys.modules, "librosa", fake_librosa)
    assert drums.beat_offset(np.zeros(100), 22050, 120) == 0.0

    fake_librosa.beat.beat_track = lambda **_kwargs: (
        120,
        np.array([0.125, 0.625, 1.125, 1.625]),
    )
    assert drums.beat_offset(np.zeros(100), 22050, 120) == pytest.approx(0.125)


def test_drum_notes_handles_no_onsets(monkeypatch):
    _stub_filter_dependencies(monkeypatch)
    fake_librosa = SimpleNamespace(
        load=lambda *_args, **_kwargs: (np.zeros(22050), 22050),
        onset=SimpleNamespace(
            onset_strength=lambda **_kwargs: np.zeros(1),
            onset_detect=lambda **_kwargs: [],
        ),
    )
    monkeypatch.setitem(sys.modules, "librosa", fake_librosa)

    assert drums.drum_notes("loop.wav", 120, align=False) == []


def test_drum_notes_classifies_hits_skips_a_quiet_tail_and_aligns_grid(monkeypatch):
    _stub_filter_dependencies(monkeypatch)
    sr = 22050
    pad = int(0.05 * sr)
    times = [0.0, 0.15, 0.8, 1.4]
    frequencies = [80, 80, 500, 8000]
    amplitudes = [0.7, 0.1, 0.5, 0.5]
    audio = np.zeros(2 * sr)
    detected = []
    for when, freq, amplitude in zip(times, frequencies, amplitudes, strict=True):
        start = int(round(when * sr))
        end = min(len(audio), start + int(0.06 * sr))
        indexes = np.arange(end - start)
        audio[start:end] = amplitude * np.sin(2 * np.pi * freq * indexes / sr)
        detected.append(pad + start)

    frames = iter([0, 1, 2, 3])
    fake_librosa = SimpleNamespace(
        load=lambda *_args, **_kwargs: (audio, sr),
        onset=SimpleNamespace(
            onset_strength=lambda **_kwargs: np.array([0.3, 0.8, 1.0, 0.5]),
            onset_detect=lambda **_kwargs: detected,
        ),
        samples_to_frames=lambda _sample: next(frames),
    )
    monkeypatch.setitem(sys.modules, "librosa", fake_librosa)
    monkeypatch.setattr(drums, "beat_offset", lambda *_args: 0.3)
    monkeypatch.setattr(drums, "_attack", lambda _y, onset, _floor, _sr: onset)
    monkeypatch.setattr(drums, "_decay_ms", lambda *_args: 200.0)

    notes = drums.drum_notes("loop.wav", 120, align=True)

    assert [note["kind"] for note in notes] == ["snare", "open hat"]
    assert notes[0]["time_bars"] == pytest.approx(0.25)
    assert notes[0]["velocity"] > 0.3
    assert notes[1]["length_bars"] == pytest.approx(1 / 16)


def test_drum_notes_skips_padded_tail_and_unaligned_pickup(monkeypatch):
    _stub_filter_dependencies(monkeypatch)
    sr = 22050
    pad = int(0.05 * sr)
    start = pad + sr - 10
    detected = [pad, start]
    fake_librosa = SimpleNamespace(
        load=lambda *_args, **_kwargs: (np.zeros(sr), sr),
        onset=SimpleNamespace(
            onset_strength=lambda **_kwargs: np.array([1.0, 0.5]),
            onset_detect=lambda **_kwargs: detected,
        ),
        samples_to_frames=lambda _sample: 0,
    )
    monkeypatch.setitem(sys.modules, "librosa", fake_librosa)
    monkeypatch.setattr(drums, "beat_offset", lambda *_args: 0.3)
    monkeypatch.setattr(drums, "_attack", lambda _y, onset, _floor, _sr: onset)

    notes = drums.drum_notes("loop.wav", 120, align=True)

    assert [note["kind"] for note in notes] == ["clap"]
    assert notes[0]["time_bars"] == pytest.approx(0.375)


@pytest.mark.parametrize(("tempo", "expected"), [(120, 120.0), (240, 120.0)])
def test_estimate_tempo_normalizes_fast_tempo(monkeypatch, tempo, expected):
    fake_librosa = SimpleNamespace(
        load=lambda *_args, **_kwargs: (np.zeros(100), 22050),
        beat=SimpleNamespace(beat_track=lambda **_kwargs: (tempo, [])),
    )
    monkeypatch.setitem(sys.modules, "librosa", fake_librosa)

    assert drums.estimate_tempo("loop.wav") == expected


def test_available_reports_missing_optional_audio_dependencies(monkeypatch):
    monkeypatch.setitem(sys.modules, "librosa", None)
    assert drums.available() is False


def test_available_requires_both_audio_dependencies(monkeypatch):
    monkeypatch.setitem(sys.modules, "librosa", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "scipy", SimpleNamespace())
    assert drums.available() is True

    monkeypatch.setitem(sys.modules, "scipy", None)
    assert drums.available() is False


def test_to_steps_filters_out_of_range_hits_and_summary_counts_kinds():
    notes = [
        {"kind": "kick", "time_bars": 0.0},
        {"kind": "kick", "time_bars": 0.0},
        {"kind": "snare", "time_bars": 1.0},
        {"kind": "outside", "time_bars": 3.0},
    ]

    assert drums.to_steps(notes, bars=1) == {"kick": [0]}
    assert drums.summary(notes) == {"kick": 2, "snare": 1, "outside": 1}
