from types import SimpleNamespace

import pytest
from fastmcp import Client

from fl_studio_mcp.server import build_server
from fl_studio_mcp.tools import mix_doctor as tools


def _snapshot(*, playing=False, levels_valid=False, peak_source="none"):
    return {
        "playing": playing,
        "track_count": 1,
        "levels_valid": levels_valid,
        "peak_window": {"source": peak_source},
        "tracks": [{"index": 0, "name": "Master", "peak_db": -4.0, "peak_max": 0.6}],
    }


def _diag_and_plan(monkeypatch, snap=None):
    snap = snap or _snapshot()
    monkeypatch.setattr(tools, "get_bridge", lambda: "bridge")
    monkeypatch.setattr(tools.md, "gather_snapshot", lambda *_a, **_k: snap)
    monkeypatch.setattr(tools.md, "diagnose", lambda _s: {
        "findings": [
            {"rule": "clipping", "severity": "high", "track": "Kick",
             "evidence": "peak 1 dBFS", "message": "Kick clips"},
            {"rule": "ungrouped", "severity": "low", "track": None,
             "evidence": "2 drums", "message": "Group them"},
        ],
        "summary": {"high": 1, "medium": 0, "low": 1},
        "notes": [],
    })
    monkeypatch.setattr(tools.md, "plan_fixes", lambda _s: {
        "summary": {"high": 1, "medium": 0, "low": 1},
        "notes": ["review"],
        "plans": [
            {"id": 1, "kind": "trim_volume", "severity": "high", "actionable": True,
             "human": "Trim kick", "reason": "clip", "track": 2, "target_fader_db": -8},
            {"id": 2, "kind": "group", "severity": "low", "actionable": False,
             "human": "Group drums", "reason": "shared bus", "args": [2, 3]},
        ],
    })


@pytest.mark.asyncio
async def test_diagnose_mix_includes_findings_and_both_proposal_shapes(monkeypatch):
    _diag_and_plan(monkeypatch, _snapshot(playing=True, levels_valid=True, peak_source="live"))
    async with Client(build_server()) as client:
        result = (await client.call_tool("fl_diagnose_mix")).data
    assert result["ok"] is True
    assert result["needs_playback"] is False
    assert "one moment" in result["guidance"]
    assert result["findings"][0]["message"] == "Kick clips"
    assert result["proposals"][0]["track"] == 2
    assert result["proposals"][0]["target_db"] == -8
    assert result["proposals"][1]["tracks"] == [2, 3]
    assert result["notes"] == ["review"]


@pytest.mark.asyncio
async def test_diagnose_mix_reports_stopped_and_snapshot_errors(monkeypatch):
    _diag_and_plan(monkeypatch)
    async with Client(build_server()) as client:
        stopped = (await client.call_tool("fl_diagnose_mix")).data
    assert stopped["needs_playback"] is True
    assert "STOPPED" in stopped["guidance"]

    monkeypatch.setattr(
        tools.md, "gather_snapshot",
        lambda *_a, **_k: (_ for _ in ()).throw(ConnectionError("offline")),
    )
    async with Client(build_server()) as client:
        failed = (await client.call_tool("fl_diagnose_mix")).data
    assert failed == {"ok": False, "error": "ConnectionError: offline"}


@pytest.mark.asyncio
async def test_apply_mix_fix_validation_dry_run_success_and_error(monkeypatch):
    monkeypatch.setattr(tools, "get_bridge", lambda: "bridge")
    async with Client(build_server()) as client:
        unsupported = (await client.call_tool(
            "fl_apply_mix_fix", {"kind": "group", "track": 1, "target_db": -3}
        )).data
        missing = (await client.call_tool(
            "fl_apply_mix_fix", {"kind": "trim_volume", "track": 1}
        )).data
    assert unsupported["ok"] is False
    assert missing["ok"] is False

    monkeypatch.setattr(
        tools,
        "safety",
        SimpleNamespace(safe_write=lambda *_a, **_k: {
            "dry_run": True, "planned": ["set volume"]
        }),
    )
    async with Client(build_server()) as client:
        preview = (await client.call_tool(
            "fl_apply_mix_fix",
            {"kind": "trim_volume", "track": 1, "target_db": -3.0},
        )).data
    assert preview["dry_run"] is True
    assert preview["planned"] == ["set volume"]

    monkeypatch.setattr(
        tools,
        "safety",
        SimpleNamespace(safe_write=lambda *_a, **_k: {
            "before": {"name": "Kick", "vol_db": 0},
            "after": {"name": "Kick", "vol_db": -3},
        }),
    )
    async with Client(build_server()) as client:
        applied = (await client.call_tool(
            "fl_apply_mix_fix",
            {"kind": "trim_volume", "track": 1, "target_db": -3.0},
        )).data
    assert applied["ok"] is True and applied["applied"] is True
    assert applied["name"] == "Kick"
    assert "undo" in applied

    monkeypatch.setattr(
        tools,
        "safety",
        SimpleNamespace(safe_write=lambda *_a, **_k: {"after": {"vol_db": -5}}),
    )
    async with Client(build_server()) as client:
        mismatch = (await client.call_tool(
            "fl_apply_mix_fix",
            {"kind": "trim_volume", "track": 1, "target_db": -3.0},
        )).data
    assert mismatch["applied"] is False

    monkeypatch.setattr(
        tools,
        "safety",
        SimpleNamespace(
            safe_write=lambda *_a, **_k: (_ for _ in ()).throw(OSError("write failed"))
        ),
    )
    async with Client(build_server()) as client:
        failed = (await client.call_tool(
            "fl_apply_mix_fix",
            {"kind": "trim_volume", "track": 1, "target_db": -3.0},
        )).data
    assert failed == {"ok": False, "error": "OSError: write failed"}


@pytest.mark.asyncio
async def test_watch_start_success_duplicate_and_exception(monkeypatch):
    monkeypatch.setattr(tools, "get_bridge", lambda: "bridge")
    monkeypatch.setattr(
        tools, "fetch_all_pages",
        lambda *_a: {"tracks": [{"i": 0}, {"index": 4}]},
    )

    class Watcher:
        def start(self, bridge, indices, *, interval_ms):
            assert bridge == "bridge"
            assert indices == [0, 4]
            return {"ok": True, "watching": 2, "interval_ms": interval_ms}

    monkeypatch.setattr(tools.md, "get_watcher", lambda: Watcher())
    async with Client(build_server()) as client:
        started = (await client.call_tool("fl_mix_watch_start", {"interval_ms": 200})).data
    assert started["watching_tracks"] == 2
    assert started["interval_ms"] == 200

    class DuplicateWatcher:
        def start(self, *_a, **_k):
            return {"ok": False, "error": "already running"}

    monkeypatch.setattr(tools.md, "get_watcher", lambda: DuplicateWatcher())
    async with Client(build_server()) as client:
        duplicate = (await client.call_tool("fl_mix_watch_start")).data
    assert duplicate["ok"] is False and "already running" in duplicate["hint"]

    monkeypatch.setattr(
        tools, "fetch_all_pages",
        lambda *_a: (_ for _ in ()).throw(RuntimeError("list failed")),
    )
    async with Client(build_server()) as client:
        failed = (await client.call_tool("fl_mix_watch_start")).data
    assert failed["error"] == "RuntimeError: list failed"


@pytest.mark.asyncio
async def test_watch_status_and_stop_empty_error_and_success(monkeypatch):
    class Watcher:
        def status(self):
            return {"running": True, "reads": 5}

        def stop(self):
            return ({}, 0, 1.25)

    watcher = Watcher()
    monkeypatch.setattr(tools.md, "get_watcher", lambda: watcher)
    async with Client(build_server()) as client:
        status = (await client.call_tool("fl_mix_watch_status")).data
        empty = (await client.call_tool("fl_mix_watch_stop")).data
    assert status == {"ok": True, "running": True, "reads": 5}
    assert empty["ok"] is False and empty["reads"] == 0

    watcher.stop = lambda: ({1: 0.5}, 3, 5.25)
    _diag_and_plan(monkeypatch, _snapshot(playing=False, levels_valid=True, peak_source="watch"))
    async with Client(build_server()) as client:
        result = (await client.call_tool("fl_mix_watch_stop")).data
    assert result["ok"] is True
    assert result["peak_source"] == "watch (full-song running max)"
    assert result["watch"] == {"reads": 3, "elapsed_s": 5.2}

    watcher.stop = lambda: (_ for _ in ()).throw(OSError("stop failed"))
    async with Client(build_server()) as client:
        failed = (await client.call_tool("fl_mix_watch_stop")).data
    assert failed == {"ok": False, "error": "OSError: stop failed"}


@pytest.mark.asyncio
async def test_gain_stage_handles_no_levels_watch_and_snapshot(monkeypatch):
    monkeypatch.setattr(tools, "get_bridge", lambda: "bridge")
    watcher = SimpleNamespace(last_max=lambda: {})
    monkeypatch.setattr(tools.md, "get_watcher", lambda: watcher)
    monkeypatch.setattr(
        tools.md, "gather_snapshot",
        lambda *_a, **_k: _snapshot(playing=False, levels_valid=False),
    )
    async with Client(build_server()) as client:
        no_levels = (await client.call_tool("fl_gain_stage")).data
    assert no_levels["needs_levels"] is True

    plan = {
        "plans": [{"id": 1, "kind": "trim_volume", "severity": "medium", "track": 1,
                   "track_name": "Kick", "target_fader_db": -8, "human": "trim",
                   "reason": "peak", "alternative": False}],
        "notes": ["source trim"], "target_db": -9, "band": [-12, -6],
    }
    watcher.last_max = lambda: {1: 0.8}
    monkeypatch.setattr(
        tools.md, "gather_snapshot",
        lambda *_a, **kw: _snapshot(
            playing=False, levels_valid=True,
            peak_source="watch" if kw.get("peaks_override") else "snapshot",
        ),
    )
    monkeypatch.setattr(tools.md, "gain_stage_plan", lambda _snap: plan)
    async with Client(build_server()) as client:
        result = (await client.call_tool("fl_gain_stage")).data
    assert result["peak_source"] == "watch (full-song)"
    assert result["proposals"][0]["target_db"] == -8
    assert result["aim_db"] == -9

    watcher.last_max = lambda: {}
    async with Client(build_server()) as client:
        snapshot_result = (await client.call_tool("fl_gain_stage")).data
    assert snapshot_result["peak_source"] == "snapshot"

    monkeypatch.setattr(
        tools.md, "gain_stage_plan",
        lambda _snap: (_ for _ in ()).throw(ValueError("planner failed")),
    )
    async with Client(build_server()) as client:
        failed = (await client.call_tool("fl_gain_stage")).data
    assert failed["error"] == "ValueError: planner failed"


@pytest.mark.asyncio
async def test_reference_match_invalid_needs_levels_and_comparison(monkeypatch):
    monkeypatch.setattr(
        "fl_studio_mcp.utils.audio_files.check_audio_file",
        lambda _path: "bad reference",
    )
    async with Client(build_server()) as client:
        invalid = (await client.call_tool(
            "fl_reference_match", {"reference_audio_path": "bad.wav"}
        )).data
    assert invalid["error"] == "bad reference"

    monkeypatch.setattr(
        "fl_studio_mcp.utils.audio_files.check_audio_file", lambda _path: None
    )
    monkeypatch.setattr(
        "fl_studio_mcp.tools.audio.analyze_bands",
        lambda _path: {"peak_db": -3, "bands_pct": {"low": 0, "mid": 40, "high": 60}},
    )
    monkeypatch.setattr(tools, "get_bridge", lambda: "bridge")
    watcher = SimpleNamespace(last_max=lambda: {})
    monkeypatch.setattr(tools.md, "get_watcher", lambda: watcher)
    monkeypatch.setattr(
        tools.md, "gather_snapshot",
        lambda *_a, **_k: _snapshot(playing=False, levels_valid=False),
    )
    async with Client(build_server()) as client:
        no_levels = (await client.call_tool(
            "fl_reference_match", {"reference_audio_path": "ref.wav"}
        )).data
    assert no_levels["needs_levels"] is True

    snap = _snapshot(playing=True, levels_valid=True, peak_source="snapshot")
    snap["tracks"] += [
        {"index": 1, "name": "Bass", "peak_db": -6, "peak_max": 0.5, "mute": False},
    ]
    monkeypatch.setattr(tools.md, "gather_snapshot", lambda *_a, **_k: snap)
    monkeypatch.setattr(
        tools.md, "mix_band_balance",
        lambda _snap: {"bands_pct": {"low": 50, "mid": 30, "high": 20}},
    )
    async with Client(build_server()) as client:
        result = (await client.call_tool(
            "fl_reference_match", {"reference_audio_path": "ref.wav"}
        )).data
    assert result["ok"] is True
    assert result["level_delta_db"] == -1
    assert result["band_comparison"]["low"]["rough_db"] == 37.0
    assert result["your_mix_peak_db"] == -4

    snap["tracks"] = [{"index": 1, "name": "Bass", "peak_db": None, "peak_max": 0.5}]
    snap["peak_window"]["source"] = "snapshot"
    async with Client(build_server()) as client:
        no_master = (await client.call_tool(
            "fl_reference_match", {"reference_audio_path": "ref.wav"}
        )).data
    assert no_master["your_mix_peak_db"] is None
    assert no_master["level_delta_db"] is None


@pytest.mark.asyncio
async def test_reference_match_reports_analysis_errors(monkeypatch):
    monkeypatch.setattr(
        "fl_studio_mcp.utils.audio_files.check_audio_file", lambda _path: None
    )
    monkeypatch.setattr(
        "fl_studio_mcp.tools.audio.analyze_bands",
        lambda _path: (_ for _ in ()).throw(RuntimeError("analysis failed")),
    )
    async with Client(build_server()) as client:
        failed = (await client.call_tool(
            "fl_reference_match", {"reference_audio_path": "ref.wav"}
        )).data
    assert failed["error"] == "RuntimeError: analysis failed"
