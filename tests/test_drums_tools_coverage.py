from types import SimpleNamespace

import pytest
from fastmcp import Client

from fl_studio_mcp.music import drums as music_drums
from fl_studio_mcp.music import midi_export
from fl_studio_mcp.server import build_server
from fl_studio_mcp.tools import drums as tools


@pytest.mark.parametrize(("bpm", "expected"), [(None, 128.0), (90, 90.0)])
def test_drum_report_computes_preview_and_optional_midi(monkeypatch, tmp_path, bpm, expected):
    notes = [
        {"pitch": 36, "time_bars": 0.0, "length_bars": 0.1, "velocity": 0.9, "kind": "kick"},
        {"pitch": 38, "time_bars": 0.25, "length_bars": 0.1, "velocity": 0.8, "kind": "snare"},
    ]
    monkeypatch.setattr(music_drums, "estimate_tempo", lambda _path: 128)
    monkeypatch.setattr(music_drums, "drum_notes", lambda _path, _bpm: notes)
    monkeypatch.setattr(
        music_drums, "to_steps",
        lambda _notes, *, bars, start_bar: {"kick": [0], "snare": [4]},
    )
    monkeypatch.setattr(music_drums, "summary", lambda _notes: {"kick": 1, "snare": 1})
    writes = []
    monkeypatch.setattr(
        midi_export, "write_midi",
        lambda patterns, actual_bpm, path: writes.append((patterns, actual_bpm, path)),
    )
    out = tools.drum_report(
        "loop.wav", bpm, bars=2, start_bar=1, midi_out=str(tmp_path / "loop.mid")
    )
    assert out["bpm_used"] == expected
    assert out["hits"] == 2
    assert out["counts"] == {"kick": 1, "snare": 1}
    assert out["preview"]["kick"] == "x" + "." * 31
    assert out["preview"]["snare"] == "....x" + "." * 27
    assert out["midi_file"].endswith("loop.mid")
    assert writes[0][1] == expected
    assert writes[0][0][0]["channel"] == 9
    assert writes[0][0][0]["notes"][0]["pitch"] == 36


@pytest.mark.asyncio
async def test_extract_drums_handles_guards_and_bad_kinds(monkeypatch):
    monkeypatch.setattr(tools, "check_audio_file", lambda _path: "bad audio")
    async with Client(build_server()) as client:
        rejected = (await client.call_tool(
            "fl_extract_drums", {"path": "bad.wav"}
        )).data
    assert rejected == {"ok": False, "error": "bad audio"}

    monkeypatch.setattr(tools, "check_audio_file", lambda _path: None)
    monkeypatch.setattr(music_drums, "available", lambda: False)
    async with Client(build_server()) as client:
        unavailable = (await client.call_tool(
            "fl_extract_drums", {"path": "loop.wav"}
        )).data
    assert "not installed" in unavailable["error"]

    monkeypatch.setattr(music_drums, "available", lambda: True)
    async with Client(build_server()) as client:
        unknown = (await client.call_tool(
            "fl_extract_drums",
            {"path": "loop.wav", "to_channels": {"tom": 1}},
        )).data
    assert unknown["ok"] is False
    assert "unknown kinds" in unknown["error"]


@pytest.mark.asyncio
async def test_extract_drums_reports_detector_failure_and_export_without_channels(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(tools, "check_audio_file", lambda _path: None)
    monkeypatch.setattr(music_drums, "available", lambda: True)
    monkeypatch.setattr(tools, "_EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(tools.time, "time", lambda: 100)
    monkeypatch.setattr(
        tools, "drum_report",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("analysis stopped")),
    )
    async with Client(build_server()) as client:
        failed = (await client.call_tool(
            "fl_extract_drums", {"path": "loop.wav"}
        )).data
    assert failed == {"ok": False, "error": "RuntimeError: analysis stopped"}

    report = {
        "bpm_used": 120,
        "steps": {"kick": [0], "snare": [4]},
        "midi_file": str(tmp_path / "loop.mid"),
    }
    monkeypatch.setattr(tools, "drum_report", lambda *_a, **_k: report)
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_extract_drums", {"path": "loop.wav", "bars": 2, "start_bar": 1}
        )).data
    assert result["ok"] is True
    assert result["steps"] == report["steps"]
    assert result["midi_file"] == report["midi_file"]


@pytest.mark.asyncio
async def test_extract_drums_writes_channels_and_reports_mismatch_or_write_error(monkeypatch):
    monkeypatch.setattr(tools, "check_audio_file", lambda _path: None)
    monkeypatch.setattr(music_drums, "available", lambda: True)
    monkeypatch.setattr(
        tools, "drum_report",
        lambda *_a, **_k: {
            "steps": {"kick": [0, 8], "snare": [4]},
            "bpm_used": 120,
        },
    )
    monkeypatch.setattr(tools, "get_bridge", lambda: "bridge")
    writes = []

    def safe_group(_bridge, **kwargs):
        writes.extend(kwargs["writes"])
        return {"after": [{"steps": [0, 8]}, {"steps": [4]}]}

    monkeypatch.setattr(
        tools, "safety", SimpleNamespace(safe_write_group=safe_group)
    )
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_extract_drums",
            {"path": "loop.wav", "bars": 2,
             "to_channels": {"kick": 1, "snare": 2}},
        )).data
    assert result["ok"] is True
    assert result["written"] == {"kick": [0, 8], "snare": [4]}
    assert result["not_written"] == []
    assert len(writes) == 2
    assert writes[0]["params"] == {"channel": 1, "steps": [0, 8], "length": 32}
    assert writes[0]["restore"]({"steps": [1]})["params"]["steps"] == [1]

    monkeypatch.setattr(
        tools, "safety",
        SimpleNamespace(safe_write_group=lambda *_a, **_k: {
            "after": [{"steps": []}, {"steps": [4]}]
        }),
    )
    async with Client(build_server()) as client:
        mismatch = (await client.call_tool(
            "fl_extract_drums",
            {"path": "loop.wav", "to_channels": {"kick": 1, "snare": 2}},
        )).data
    assert mismatch["ok"] is False
    assert mismatch["not_written"] == ["kick"]

    monkeypatch.setattr(
        tools, "safety",
        SimpleNamespace(safe_write_group=lambda *_a, **_k: (
            _ for _ in ()
        ).throw(OSError("port disconnected"))),
    )
    async with Client(build_server()) as client:
        error = (await client.call_tool(
            "fl_extract_drums",
            {"path": "loop.wav", "to_channels": {"kick": 1}},
        )).data
    assert error["ok"] is False
    assert error["error"] == "OSError: port disconnected"
    assert error["steps"] == {"kick": [0, 8], "snare": [4]}
