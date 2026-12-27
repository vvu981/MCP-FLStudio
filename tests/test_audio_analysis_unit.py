import sys
import types

import numpy as np
import pytest
from fastmcp import Client

from fl_studio_mcp.server import build_server
from fl_studio_mcp.tools import audio


def _fake_librosa():
    return types.SimpleNamespace(
        load=lambda *_a, **_k: (np.array([0.0, 0.5, -0.5]), 22050),
        get_duration=lambda **_k: 1.234,
        beat=types.SimpleNamespace(beat_track=lambda **_k: (np.array([200.0]), [1, 2, 3])),
        feature=types.SimpleNamespace(
            chroma_cqt=lambda **_k: np.tile(np.arange(12)[:, None], (1, 2))
        ),
        onset=types.SimpleNamespace(onset_detect=lambda **_k: [1, 2]),
        stft=lambda *_a, **_k: np.array([[1.0], [2.0], [3.0]]),
        fft_frequencies=lambda **_k: np.array([100.0, 1000.0, 5000.0]),
        note_to_hz=lambda note: {"C2": 65.4, "C7": 2093.0}.get(note, 440.0),
        midi_to_note=lambda midi, **_k: f"N{midi}",
        times_like=lambda f0, **_k: np.arange(len(f0)) / 10.0,
        hz_to_midi=lambda hz: np.where(hz > 0, 69 + 12 * np.log2(np.maximum(hz, 1) / 440), np.nan),
        resample=lambda y, **_k: y,
    )


def test_key_estimator_recognizes_profile_and_marks_estimate():
    profile = np.array(audio._KS_MAJOR)
    result = audio.estimate_key(profile)
    assert result["key"] == "C major"
    assert result["tonic"] == "C"
    assert result["mode"] == "major"
    assert result["confidence"] == 1
    assert result["estimated"] is True


def test_audio_analyze_reports_octave_halved_tempo(monkeypatch):
    fake = _fake_librosa()
    monkeypatch.setitem(sys.modules, "librosa", fake)
    monkeypatch.setattr(audio, "estimate_key", lambda _chroma: {"key": "C major"})
    fake.beat.beat_track = lambda **_k: (np.array([200.0]), [1, 2, 3])
    result = audio.audio_analyze("demo.wav")
    assert result["duration_sec"] == 1.23
    assert result["tempo_bpm"] == 200
    assert result["tempo_bpm_likely"] == 100
    assert result["beats"] == 3
    assert result["onsets"] == 2
    assert result["key"] == {"key": "C major"}


@pytest.mark.parametrize(
    ("signal", "expected_rms", "expected_peak"),
    [(np.array([0.0, 0.5, -0.5]), -7.8, -6.0), (np.array([]), None, None)],
)
def test_analyze_bands_reports_energy_shares_and_silence(
    monkeypatch, signal, expected_rms, expected_peak
):
    fake = _fake_librosa()
    fake.load = lambda *_a, **_k: (signal, 22050)
    monkeypatch.setitem(sys.modules, "librosa", fake)
    if not signal.any():
        result = audio.analyze_bands("silence.wav")
        assert result == {"path": "silence.wav", "error": "empty audio"}
        return
    result = audio.analyze_bands("demo.wav")
    assert result["rms_db"] == expected_rms
    assert result["peak_db"] == expected_peak
    assert result["bands_pct"] == {"low": 7.1, "mid": 28.6, "high": 64.3}
    assert result["duration_sec"] == 1.23


@pytest.mark.parametrize(
    ("engine", "available", "expected"),
    [
        ("auto", True, "crepe"),
        ("auto", False, "pyin"),
        ("crepe", False, "pyin"),
        ("pyin", True, "pyin"),
        ("unsupported", True, "pyin"),
    ],
)
def test_pitch_engine_resolution(monkeypatch, engine, available, expected):
    monkeypatch.setattr(audio, "_crepe_available", lambda: available)
    assert audio.resolve_pitch_engine(engine) == expected


def test_pitch_engine_reads_environment_and_probes_optional_imports(monkeypatch):
    monkeypatch.setattr(audio, "_crepe_available", lambda: False)
    monkeypatch.setenv("FLSTUDIO_MCP_PITCH_ENGINE", "CREPE")
    assert audio.resolve_pitch_engine() == "pyin"
    monkeypatch.setenv("FLSTUDIO_MCP_PITCH_ENGINE", "PYIN")
    assert audio.resolve_pitch_engine() == "pyin"

    original_import = __import__

    def missing_torch(name, *args, **kwargs):
        if name == "torch":
            raise ImportError("not installed")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", missing_torch)
    assert audio._crepe_available() is False


def test_crepe_availability_requires_both_optional_packages(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", types.ModuleType("torch"))
    monkeypatch.setitem(sys.modules, "torchcrepe", types.ModuleType("torchcrepe"))
    assert audio._crepe_available() is True

    original_import = __import__

    def missing_crepe(name, *args, **kwargs):
        if name == "torchcrepe":
            raise RuntimeError("broken optional dependency")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", missing_crepe)
    assert audio._crepe_available() is False


def test_pitch_pyin_normalizes_nan_confidence(monkeypatch):
    fake = _fake_librosa()
    fake.pyin = lambda *_a, **_k: (
        np.array([220.0, np.nan]), np.array([True, False]), np.array([0.9, np.nan])
    )
    monkeypatch.setitem(sys.modules, "librosa", fake)
    f0, confidence, times = audio._pitch_pyin(np.zeros(4), 22050, 60, 1000)
    assert np.isnan(f0[1])
    assert confidence.tolist() == [0.9, 0.0]
    assert times.tolist() == [0.0, 0.1]


class _Tensor:
    def __init__(self, value):
        self.value = np.asarray(value)

    def unsqueeze(self, _axis):
        return self

    def squeeze(self, _axis):
        return self

    def cpu(self):
        return self

    def numpy(self):
        return self.value


def test_pitch_crepe_resamples_and_filters_low_confidence_frames(monkeypatch):
    fake = _fake_librosa()
    resamples = []
    fake.resample = lambda y, **kw: resamples.append(kw) or y
    monkeypatch.setitem(sys.modules, "librosa", fake)
    torch = types.SimpleNamespace(float32="float32", tensor=lambda y, **_k: _Tensor(y))
    torchcrepe = types.SimpleNamespace(
        predict=lambda *_a, **_k: (_Tensor([220, 330, 440]), _Tensor([0.2, 0.3, 0.9]))
    )
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "torchcrepe", torchcrepe)
    f0, confidence, times = audio._pitch_crepe(
        np.ones(8), 44100, 60, 1000, voiced_floor=0.3, hop_sec=0.02
    )
    assert resamples == [{"orig_sr": 44100, "target_sr": 16000}]
    assert np.isnan(f0[0])
    assert f0[1:].tolist() == [330, 440]
    assert confidence.tolist() == [0.2, 0.3, 0.9]
    assert times.tolist() == [0, 0.02, 0.04]


def test_segment_notes_splits_pitch_and_silence_and_discards_short_notes(monkeypatch):
    fake = _fake_librosa()
    monkeypatch.setitem(sys.modules, "librosa", fake)
    f0 = np.array([440, 440, 0, 440, 494, 494], dtype=float)
    conf = np.array([0.8, 0.6, 0.2, 0.9, 0.7, 0.9])
    times = np.arange(6) * 0.1
    notes = audio._segment_notes(f0, conf, times, min_note_sec=0.09)
    assert [note[0] for note in notes] == [69, 69, 71]
    assert [note[1] for note in notes] == pytest.approx([0.0, 0.3, 0.4])
    assert [note[2] for note in notes] == pytest.approx([0.2, 0.1, 0.1])
    assert [note[3] for note in notes] == pytest.approx([0.7, 0.9, 0.8])


def test_extract_melody_keeps_confident_notes_and_quantizes(monkeypatch):
    fake = _fake_librosa()
    fake.beat.beat_track = lambda **_k: (np.array([200]), [])
    monkeypatch.setitem(sys.modules, "librosa", fake)
    monkeypatch.setattr(audio, "resolve_pitch_engine", lambda _engine: "pyin")
    monkeypatch.setattr(
        audio, "_pitch_pyin",
        lambda *_a: (np.array([440.0]), np.array([0.9]), np.array([0.51])),
    )
    monkeypatch.setattr(audio, "_segment_notes", lambda *_a: [
        (69, 0.51, 0.5, 0.9), (72, 1.0, 0.5, 0.2)
    ])
    result = audio.audio_extract_melody("lead.wav", quantize=0.25, min_conf=0.8)
    assert result["bpm_used"] == 100
    assert result["note_count"] == 2
    assert result["kept_count"] == 1
    assert result["notes"][1]["kept"] is False
    assert result["bridge_notes"] == [
        {"pitch": 69, "time_bars": 0.25, "length_bars": 0.25, "velocity": 0.787}
    ]
    assert result["filters"]["voiced_floor"] is None


def test_extract_melody_explicit_bpm_and_unquantized_path(monkeypatch):
    monkeypatch.setitem(sys.modules, "librosa", _fake_librosa())
    monkeypatch.setattr(audio, "resolve_pitch_engine", lambda _engine: "crepe")
    monkeypatch.setattr(
        audio, "_pitch_crepe",
        lambda *_a, **_k: (np.array([440.0]), np.array([0.9]), np.array([0.0])),
    )
    monkeypatch.setattr(audio, "_segment_notes", lambda *_a: [(69, 0.31, 0.2, 0.9)])
    result = audio.audio_extract_melody(
        "lead.wav", bpm=120, quantize=0, min_conf=None, engine="crepe", voiced_floor=0.6
    )
    assert result["bpm_used"] == 120
    assert result["filters"]["voiced_floor"] == 0.6
    assert result["filters"]["min_conf"] == 0.8
    assert result["bridge_notes"][0]["time_bars"] == pytest.approx(0.155)


def test_chord_names_grouping_and_bar_progression():
    assert audio._chord_name([0, 4, 7]) == "C"
    assert audio._chord_name([2, 5, 9]) == "Dm"
    assert audio._chord_name([0, 1, 6]) is None
    events = [
        (0.0, 1.0, 60, 0.8),
        (0.01, 1.0, 64, 0.7),
        (0.02, 1.0, 67, 0.9),
        (2.0, 2.2, 62, 0.4),
    ]
    groups = audio._group_chords(events, window_sec=0.03)
    assert len(groups) == 2
    assert groups[0]["pitches"] == [60, 64, 67]
    progression = audio._bar_progression(events, barlen=2.0)
    assert progression[0]["chord"] == "C"
    assert progression[1]["notes"] == ["D"]


def test_basic_pitch_model_discovery_and_availability(monkeypatch, tmp_path):
    package_dir = tmp_path / "basic_pitch"
    package_dir.mkdir()
    package = types.ModuleType("basic_pitch")
    package.__file__ = str(package_dir / "__init__.py")
    inference = types.ModuleType("basic_pitch.inference")
    package.inference = inference
    monkeypatch.setitem(sys.modules, "basic_pitch", package)
    monkeypatch.setitem(sys.modules, "basic_pitch.inference", inference)
    model = package_dir / "saved_models" / "icassp_2022" / "nmp.onnx"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"model")
    assert audio._onnx_model_path() == str(model)
    monkeypatch.setitem(sys.modules, "onnxruntime", types.ModuleType("onnxruntime"))
    assert audio.chords_available() is True
    model.unlink()
    assert audio.chords_available() is False


def test_chords_availability_contains_optional_import_errors(monkeypatch):
    original_import = __import__

    def missing_runtime(name, *args, **kwargs):
        if name == "onnxruntime":
            raise ImportError("onnx runtime missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", missing_runtime)
    assert audio.chords_available() is False


def test_basic_pitch_import_restores_logging_when_import_fails(monkeypatch):
    calls = []

    def fail_import(_name, *_args, **_kwargs):
        raise ImportError("basic pitch missing")

    monkeypatch.setattr(audio.logging, "disable", lambda level: calls.append(level))
    monkeypatch.setattr("builtins.__import__", fail_import)
    with pytest.raises(ImportError, match="basic pitch missing"):
        audio._import_basic_pitch()
    assert calls == [audio.logging.WARNING, audio.logging.NOTSET]


def test_extract_chords_builds_bridge_notes_and_writes_optional_midi(monkeypatch):
    fake = _fake_librosa()
    monkeypatch.setitem(sys.modules, "librosa", fake)
    package = types.ModuleType("basic_pitch")
    package.__path__ = []
    inference = types.ModuleType("basic_pitch.inference")
    midi = types.SimpleNamespace(writes=[])
    midi.write = lambda path: midi.writes.append(path)
    inference.predict = lambda *_a, **_k: (
        None, midi, [(0.0, 0.5, 60, 0.1), (0.01, 0.5, 64, 0.9), (0.02, 0.5, 67, 1.5)]
    )
    monkeypatch.setitem(sys.modules, "basic_pitch", package)
    monkeypatch.setitem(sys.modules, "basic_pitch.inference", inference)
    monkeypatch.setattr(audio, "_onnx_model_path", lambda: "model.onnx")
    result = audio.audio_extract_chords(
        "keys.wav", bpm=120, midi_out="out.mid", include_notes=True, max_notes=2
    )
    assert result["note_count"] == 3
    assert result["chord_count"] == 1
    assert result["notes_truncated"] is True
    assert len(result["bridge_notes"]) == 2
    assert result["bridge_notes"][0]["velocity"] == 0.2
    assert result["bridge_notes"][2 - 1]["velocity"] == 0.9
    assert midi.writes == ["out.mid"]
    assert result["progression"][0]["chord"] == "C"


def test_extract_chords_autodetects_and_rejects_missing_model(monkeypatch):
    fake = _fake_librosa()
    fake.beat.beat_track = lambda **_k: (np.array([240]), [])
    monkeypatch.setitem(sys.modules, "librosa", fake)
    package = types.ModuleType("basic_pitch")
    package.__path__ = []
    inference = types.ModuleType("basic_pitch.inference")
    inference.predict = lambda *_a, **_k: (None, None, [])
    monkeypatch.setitem(sys.modules, "basic_pitch", package)
    monkeypatch.setitem(sys.modules, "basic_pitch.inference", inference)
    monkeypatch.setattr(audio, "_onnx_model_path", lambda: "model.onnx")
    result = audio.audio_extract_chords("keys.wav")
    assert result["bpm_used"] == 120
    assert result["note_count"] == 0
    monkeypatch.setattr(audio, "_onnx_model_path", lambda: None)
    with pytest.raises(RuntimeError, match="model not found"):
        audio.audio_extract_chords("keys.wav", bpm=120)


@pytest.mark.asyncio
async def test_audio_tool_wrappers_cover_success_and_error_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(audio, "check_audio_file", lambda _path: None)
    monkeypatch.setattr(audio, "audio_analyze", lambda _path: {"tempo_bpm": 120})
    monkeypatch.setattr(
        audio, "audio_extract_melody", lambda *_a, **_k: {"note_count": 1}
    )
    monkeypatch.setattr(audio, "chords_available", lambda: True)
    monkeypatch.setattr(
        audio, "audio_extract_chords", lambda *_a, **_k: {"chord_count": 1}
    )
    monkeypatch.setattr(audio, "_EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(audio.time, "time", lambda: 123)
    async with Client(build_server()) as client:
        analyzed = (await client.call_tool("fl_analyze_audio", {"path": "song.wav"})).data
        melody = (await client.call_tool("fl_extract_melody", {"path": "song.wav"})).data
        chords = (await client.call_tool(
            "fl_extract_chords", {"path": "song.wav", "save_midi": True}
        )).data
    assert analyzed["tempo_bpm"] == 120
    assert melody["note_count"] == 1
    assert chords["chord_count"] == 1


@pytest.mark.asyncio
async def test_audio_tool_wrappers_report_dependency_and_analysis_failures(monkeypatch):
    monkeypatch.setattr(audio, "check_audio_file", lambda _path: None)

    def fail_analyze(_path):
        raise ValueError("analyze failed")

    def fail_melody(*_args, **_kwargs):
        raise RuntimeError("melody failed")

    monkeypatch.setattr(audio, "audio_analyze", fail_analyze)
    monkeypatch.setattr(audio, "audio_extract_melody", fail_melody)
    monkeypatch.setattr(audio, "chords_available", lambda: False)
    async with Client(build_server()) as client:
        analyzed = (await client.call_tool("fl_analyze_audio", {"path": "song.wav"})).data
        melody = (await client.call_tool("fl_extract_melody", {"path": "song.wav"})).data
        chords = (await client.call_tool("fl_extract_chords", {"path": "song.wav"})).data
    assert analyzed["ok"] is False and "analyze failed" in analyzed["error"]
    assert melody["ok"] is False and "melody failed" in melody["error"]
    assert chords["ok"] is False and "not installed" in chords["error"]


@pytest.mark.asyncio
async def test_audio_tool_wrappers_convert_invalid_path_and_chord_exceptions(monkeypatch):
    monkeypatch.setattr(audio, "check_audio_file", lambda _path: "bad audio")
    async with Client(build_server()) as client:
        results = [
            (await client.call_tool("fl_analyze_audio", {"path": "bad.wav"})).data,
            (await client.call_tool("fl_extract_melody", {"path": "bad.wav"})).data,
            (await client.call_tool("fl_extract_chords", {"path": "bad.wav"})).data,
        ]
    assert results == [{"ok": False, "error": "bad audio"}] * 3

    monkeypatch.setattr(audio, "check_audio_file", lambda _path: None)
    monkeypatch.setattr(audio, "chords_available", lambda: True)
    monkeypatch.setattr(
        audio, "audio_extract_chords",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("model failure")),
    )
    async with Client(build_server()) as client:
        rejected = (await client.call_tool(
            "fl_extract_chords", {"path": "keys.wav", "save_midi": False}
        )).data
    assert rejected["ok"] is False
    assert "model failure" in rejected["error"]
